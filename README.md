
# Url Shortner

## HLD

<img width="2271" height="1363" alt="image" src="https://github.com/user-attachments/assets/9370af5c-7beb-4f64-aa8c-aa366b726151" />


# System Design: URL Shortener

## 1. Requirements
Build a service that takes a long URL and generates a compact, unique short URL. When a user visits the short URL, the service redirects them to the original destination while capturing click analytics asynchronously without slowing down the redirect.

---

## 2. Database Selection: SQL vs. NoSQL
* **Choice:** Relational database (SQL — MySQL) over NoSQL.
* **Reasoning:** The data has clear relational relationships — specifically between **URL and User** and between **URL and Analytics** data — making a relational structure a natural fit. A SQL database also gives us an atomic, row-locked transaction for ID range allocation and a unique constraint on the short code, both of which NoSQL stores make harder to guarantee.

---

## 3. Back-of-the-Envelope Estimation

### Traffic
* **Writes:** 10M new URLs/month
* **Reads:** 100x read-to-write ratio = 1B reads/month
* In per-second terms: ~4 writes/sec and ~400 reads/sec on average, with peaks of up to roughly 2,000 reads/sec.

### Database Storage
* **Row Size Assumption:** 500 bytes per database row.
* **Monthly Storage:** $10\text{M rows} \times 500\text{ bytes} = 5\text{ GB/month}$.
* **Yearly Storage:** $5\text{ GB/month} \times 12 = 60\text{ GB/year}$.
* **5-Year Horizon:** $60\text{ GB/year} \times 5 = 300\text{ GB}$ over 5 years.
* **Decision:** 300 GB fits comfortably within a single database instance without needing upfront sharding.

### Cache (Redis) Storage
* **Caching Strategy:** Cache-aside, storing the hottest ~20% of a year's links in Redis for faster reads, with **LRU eviction** so cold entries get pushed out automatically as new hot links come in.
* **Cached Payload:** Only the short URL and long URL are stored in Redis (not the complete 500-byte database row), assumed at **200 bytes** per entry.
* **Redis Sizing:** ~5 GB of Redis memory based on caching 20% of the yearly volume at 200 bytes per record.

---

## 4. Functional Requirements
1. **Shorten URL:** Accept a long URL and return a unique short URL.
2. **Redirect:** Redirect users visiting the short URL to the original long URL.
3. **Click Analytics:** Track click counts and request metadata (referrer, country, device, timestamp) for each redirect.

---

## 5. Non-Functional Requirements
1. **Low Latency:** Round-trip response time must stay under **100 ms**.
2. **Reads favor availability, writes favor consistency:** A briefly stale cached redirect after an update is acceptable — we'd rather serve the old destination for a second than return a 404. Writes, however, stay strongly consistent: the ID counter uses atomic row-locking, short codes are enforced unique, and there is one source of truth (the database).
3. **High Throughput & Scalability:** Must support high read traffic and handle analytics writes in batches without creating bottlenecks on the database or message broker.
4. **Eventual Consistency for Analytics:** Click analytics are updated asynchronously rather than synchronously on every redirect, so analytics can be eventually consistent.

---

## 6. Core Entities
1. **User:** Represents the user creating and managing shortened URLs.
2. **URL Mapping:** Represents the mapping between the generated short code (`short_url`), the original `long_url`, and ownership (`user_id`). Click counts are **not** stored here — they live entirely in the Analytics Mapping below.
3. **Analytics Mapping:** Represents granular click event records tied to a shortened URL — click time, country, device type, and referrer. No visitor identity or raw IP is stored.

---

## 7. APIs & System Interface

### 7.1 API Endpoints

#### User API
* `POST /api/v1/user`
  * **Purpose:** Create a new user.
  * **Input:** User registration details (email, password — password is hashed with bcrypt/argon2, never stored in plain text or encrypted-reversibly).
  * **Output:** Created user record (`user_id`).

#### URL Management APIs
* `POST /api/v1/url`
  * **Purpose:** Create a new short URL.
  * **Input:** `long_url`, `user_id`
  * **Output:** `short_url`
* `PUT /api/v1/url/{short_code}` (or `PATCH /api/v1/url/{short_code}`)
  * **Purpose:** Update an existing URL mapping (e.g., destination `long_url`).
  * **Input:** Updated `long_url`
  * **Output:** Updated URL mapping
* `DELETE /api/v1/url/{short_code}`
  * **Purpose:** Soft-delete an existing short URL mapping.
  * **Output:** Deletion confirmation

#### Redirection API
* `GET /{short_code}`
  * **Purpose:** Redirect to the original `long_url` (HTTP `302`, not `301` — so updates/deletes take effect immediately and every click can still be counted) and asynchronously log click analytics.

### 7.2 Database & System Storage Interface
* **`users` table:** Stores user accounts (`id`, name, email, hashed password, timestamps).
* **`urls` table:** Stores the mapping between `short_url` (`short_code`), `long_url`, `user_id`, and `is_deleted`. The `short_url` (`short_code`) column is **unique** and **indexed**. No click count here.
* **`click_analytics` table:** Stores granular click event records — `id`, `short_code` (FK), click time, country, device type, referrer. Click counts for a URL are derived by counting rows in this table (or a periodic rollup), never by incrementing a counter on the `urls` row.
* **Range tracking table:** Maintains a single row holding the range state (current active range / next active range / final range) so servers can lease ID blocks via an atomic transaction.

---

## 8. Data Flow

### 8.1 Write Flow (URL Creation)
1. Client sends a `long_url` to `POST /api/v1/url`.
2. Application server allocates IDs from its in-memory range of 1,000 numbers (fetched from the range-tracking database row inside an atomic transaction that increments the range by 1,000 when a new block is needed), converts the ID into a **Base62** string (`short_url` / `short_code`), and saves the mapping in the database.
3. Redis is **not** updated during the write flow; the service returns the `short_url` directly to the client.

### 8.2 Read & Analytics Flow (Redirection)
1. Client requests `GET /{short_code}`.
2. Service checks Redis first.
   * If found in Redis, it proceeds directly with the cached `long_url`.
   * If not in Redis, it fetches the record from the database (if it exists and is not soft-deleted), **updates Redis first**, and then returns the response to the user. A soft-deleted link returns `404` and is not cached.
3. Service fires a Celery task (over RabbitMQ) with the click details (short code, country, device type, referrer), as a non-blocking call, and immediately returns the `302` redirect response. If publishing to RabbitMQ itself fails, the failure is logged and the redirect is still returned — click tracking is best-effort and must never be on the critical path of the redirect.
4. **Batched write (implemented approach):** Celery workers use the **`celery-batches`** package rather than processing one click at a time.
   * The task is declared with two settings: `flush_every` (e.g. 100 clicks) and `flush_interval` (e.g. 10 seconds). The worker holds incoming click tasks in memory and hands the whole accumulated batch to the task function once either threshold is reached, whichever comes first.
   * The function performs **one bulk insert** of the whole batch into the `click_analytics` table, instead of one row-insert per click.
   * **Ordering matters:** the worker writes the batch to MySQL **first**, and only *after* the write succeeds does it acknowledge (ack) those messages back to RabbitMQ.
   * **Delivery guarantee:** because RabbitMQ keeps a message until it's acked, a worker crash before the ack (e.g. mid-batch) causes RabbitMQ to redeliver the batch to another worker — so no clicks are permanently lost. The only side effect is that a redelivered batch can occasionally be written twice, producing a few duplicate click rows. This is **"at-least-once delivery,"** an accepted trade-off for analytics data.
   * **Operational note:** the worker's `prefetch` setting must be configured high enough (or disabled) that it can actually pull in a full batch, or the buffer never fills.
   * See [11.8](#118-click-analytics-write-bottleneck--batching-implemented) for the fuller rationale and the alternatives that were considered but not used.

### 8.3 Update & Delete Flow
1. Client sends `PATCH`/`PUT` or `DELETE` to `/api/v1/url/{short_code}`.
2. Service authenticates the request and checks that the requesting user owns the link.
3. **Database is updated first** (the new `long_url`, or the `is_deleted` flag is set).
4. **Only after the database write succeeds**, the corresponding key is deleted from Redis.
   * Order matters: if the Redis key were deleted first, a read could slip in between the two steps, miss the cache, load the (about-to-be-stale) value from the database, and repopulate Redis with it — undoing the update.
5. The next read for that short code is a cache miss, fetches the fresh row from the database, and repopulates Redis.

---

## 9. High-Level Design (HLD) & Core Mechanics

### 9.1 Range-Based ID Allocation & Decimal-to-Base62 Logic
* **Range Calculation from Database Row:** A dedicated database table holds a single row tracking the range state (current active range / next active range / final range). Whenever an active server needs a new batch, it runs an atomic transaction on that row, reads the range, increments it by **1,000**, and stores that block of 1,000 in its own server memory. While running, each active server serves the next 1,000 requests from local memory without repeatedly checking range availability.
* **Decimal-to-Base62 Encoding:** Each allocated base-10 integer ID is converted into Base62 (`[0-9, a-z, A-Z]`). Because decimal-to-Base62 conversion is a 1-to-1 mapping, every unique decimal ID produces a unique short code without collision checks.
* **Contention under high concurrency (see also [11.3](#113-id-counter-row-hot-spot)):** if many servers requested a new block at the exact same moment, they'd serialize briefly on this row's lock (a few milliseconds each), not collide. Because each server only touches the row once per 1,000-ID block, contention is rare in practice; if it ever shows up, the fix is simply a larger block size (e.g. 10,000+), so servers ask for a new range less often.

### 9.2 Caching Layer (Redis)
* Redis (~5 GB provisioned, LRU eviction) sits in front of the database to absorb the 100x read load, storing only the `short_url -> long_url` mapping (~200 bytes per entry) for the top 20% of yearly traffic so redirects stay well under 100 ms.
* Redis is **not** updated on writes; on a read cache miss, if the request exists in the database, Redis is updated first before returning to the user.
* On update or delete, the database is written first, then the Redis key is explicitly deleted (see section 8.3) — Redis entries are never updated in place.
* Redis itself is a single point of failure in the current build; the ideal fix (Sentinel, not implemented in code) is covered in [11.4](#114-redis-single-point-of-failure-ideal-design--not-implemented-in-code).

### 9.3 Database Setup (Current Build)
* The current build runs against a **single MySQL instance** (one writer, no replicas). The ideal, more resilient setup — one write instance plus two read replicas — is a documented-only deep-dive item, not implemented in code; see [11.5](#115-mysql-single-point-of-failure-ideal-design--not-implemented-in-code).

---

## 10. Known Limitations
* **Guessable short codes:** Because codes come from a monotonically increasing counter, they are sequential and therefore guessable — someone could iterate through `/1`, `/2`, `/3`, etc. and enumerate every link, including ones a user intended to keep private (e.g. an unlisted document link). This is an accepted, deliberate trade-off for the current version, not an oversight. Two straightforward fixes exist if this becomes a requirement later:
  1. **Scramble the ID** before Base62 encoding (multiply by a secret constant coprime with 62⁷, take the result mod 62⁷) so codes look random but remain guaranteed collision-free.
  2. **Switch to random codes:** generate 7 random Base62 characters, rely on a unique DB constraint, and retry on the rare collision.

---

## 11. Deep Dives & Scaling Bottlenecks

### 11.1 Cache Stampede / Thundering Herd on Viral URLs
* **The problem:** if a popular cache entry expires, or Redis itself goes down, a large number of requests can miss the cache for the same key at the same instant, and all of them fall through to MySQL together — potentially overwhelming it.
* **Solution (documented only, not implemented):** a **per-key lock**. On a cache miss, the app tries to take a short-expiry lock key in Redis using `SET ... NX` (set-if-not-exists), so only one request can win it. The winner reads from MySQL, fills the cache, and releases the lock; every other request waits a few milliseconds and then reads the now-filled cache — so MySQL sees one query instead of many. Two refinements help further: adding small random jitter to cache TTLs so many keys don't expire in lockstep, and proactively refreshing the hottest keys just before they expire.
* **Why this is mild at current scale:** concurrent cache misses for one key are capped by the number of threads able to process requests at once (e.g. roughly 30 concurrent misses across 3 containers × 10 threads, not millions), and the database's connection pool is small, so any excess requests queue for a free connection rather than crashing the database.

### 11.2 Database Connection Pool Exhaustion & Row Contention
* **The problem:** MySQL has a hard cap on total connections (`max_connections`, default 151). Each app server (and each Celery worker) keeps its own small pool of connections, reused across requests. As more servers, worker processes, and threads are added, the total connection count — `servers × worker processes × pool size` — can approach or exceed MySQL's limit, causing new connections to be refused or requests to queue.
* **Fix:**
  * Keep each app server's pool deliberately small (roughly 10–15 connections), leaving headroom so more servers can be added later without hitting the limit.
  * For larger fleets, place a **connection proxy** (e.g. **ProxySQL**) between the app servers and MySQL. The proxy multiplexes many app-side connections onto a small number of real database connections.
  * The proxy itself must not become a new single point of failure or bottleneck — run two or more proxy instances behind a load balancer or a failover IP, the same redundancy pattern used for Redis Sentinel.
  * Row-by-row writes (e.g. per-click inserts) are also replaced with atomic bulk updates wherever possible — see the click-analytics batching in [8.2](#82-read--analytics-flow-redirection) and [11.8](#118-click-analytics-write-bottleneck--batching-implemented).
* Keep the throughput numbers from the estimation section (~4 writes/sec, ~400 reads/sec average, ~2,000 reads/sec peak) in mind when sizing pools — MySQL buffer-pool memory sizing itself is out of scope for this document.

### 11.3 ID-Counter Row Hot Spot
* **The problem:** every server leases a new block of IDs by updating the same single range-tracking row (see [9.1](#91-range-based-id-allocation-and-decimal-to-base62-logic)), which is row-locked during the update. Under heavy concurrency, could many servers requesting a block at once become a bottleneck?
* **Why it's not, in practice:** two parallel requests to update that row simply serialize — whichever transaction gets there first holds the lock for a few milliseconds, and the other waits briefly before getting its own (now-updated) range. Since each server only touches this row once per block of 1,000+ IDs, not once per request, lock contention stays rare even with many servers.
* **If it ever becomes a problem:** increase the block size (e.g. from 1,000 to 10,000 or more), so servers request a new range far less often.

### 11.4 Redis Single Point of Failure (ideal design — not implemented in code)
* **The problem:** the current build runs a single Redis instance. If it goes down, every read falls through to MySQL at once (see the cache stampede scenario in [11.1](#111-cache-stampede--thundering-herd-on-viral-urls)).
* **Ideal fix:** **Redis Sentinel** — a primary instance plus a replica, with separate Sentinel processes that monitor both and automatically promote the replica to primary on failure.
* **Why not Redis Cluster:** Cluster shards data across multiple nodes (each with its own replica), which solves both scale and failover — but is unnecessary here, since the full cached dataset (~5 GB) comfortably fits on a single node. Sentinel alone covers the failover need without the added complexity of sharding.

### 11.5 MySQL Single Point of Failure (ideal design — not implemented in code)
* **The problem:** the current build runs against a single MySQL instance with no replicas (see [9.3](#93-database-setup-current-build)).
* **Ideal fix:** one **write instance** plus **two read replicas**. Reads (99% of traffic) are spread across the two replicas, leaving the writer to handle only writes; a replica can be promoted to writer if the original writer fails.
* **Replica lag is an accepted trade-off:** replicas can lag slightly behind the writer, meaning a read from a replica could occasionally be a moment stale — this is consistent with the already-stated NFR that reads favor availability over strict consistency (see [5.2](#5-non-functional-requirements)).

### 11.6 RabbitMQ Going Down (ideal design — not implemented in code)
* **The problem:** click events flow through a single RabbitMQ broker. If it goes down, every Celery worker loses access to the queue at the same time — running more Celery workers adds processing capacity but doesn't help if the broker itself is unavailable, since they all read from the same broker.
* **Ideal fix:** a **RabbitMQ cluster** (e.g. three nodes) using **quorum queues**, which replicate each message across the cluster's nodes. If one node goes down, another node already has the messages and takes over — Celery simply connects to the cluster rather than a single node. This mirrors the same spirit as Redis Sentinel, applied to the message broker instead of the cache.
* **App-level behavior either way:** the redirect must never fail just because publishing the click event failed (see [8.2](#82-read--analytics-flow-redirection), step 3) — a RabbitMQ outage degrades analytics, not the user-facing redirect.

### 11.7 Abuse & Rate Limiting
* **Per-IP rate limiting:** enforced at the load balancer or API gateway, so abusive traffic is rejected before it ever reaches the app servers.
* **Per-user rate limiting on link creation:** added on top of the per-IP limit, since many legitimate users can share one IP (e.g. an office network) and IPs can also rotate, making a pure IP-based limit easy to both over- and under-trigger.
* **Asymmetric limits:** link *creation* gets a noticeably stricter limit than redirect/lookup traffic, since creation is the more expensive and more abusable operation.

### 11.8 Click Analytics Write Bottleneck & Batching (Implemented)
* **The problem:** writing click data directly to the database on every single redirect — or dispatching one individual Celery task per click — creates a severe write bottleneck at high scale: RabbitMQ gets flooded with millions of individual messages, and Celery workers end up performing one database write per click.
* **Implemented solution:** as described in [8.2](#82-read--analytics-flow-redirection), Celery workers use the `celery-batches` package to accumulate clicks in memory and perform a single bulk insert per batch (flushed by count or by time, whichever comes first), writing to MySQL before acknowledging the batch back to RabbitMQ. This was chosen over firing one Celery task per click, since one-row-at-a-time database writes are not considered production-grade at scale.

### 11.9 Alternative Batching Approaches Considered (Not Used)
These were discussed and ruled out in favor of `celery-batches` (section 8.2 / 11.8), but are worth knowing for a design discussion:
* **Redis List Buffer + Celery Beat:** push each click event onto a single Redis List; a Celery Beat–scheduled task runs every few minutes, pops all accumulated events, aggregates them in memory, and performs one bulk DB write. Avoids flooding RabbitMQ with individual tasks, but requires managing an extra buffer and schedule outside of Celery's own task-delivery guarantees.
* **RabbitMQ + Celery Canvas `group`:** bundle multiple task signatures into a Canvas `group` that runs concurrently, with a single callback task fired once the whole group completes, which performs one bulk `UPSERT`. Workers still process individual tasks; only the final aggregation step is batched.

---

## 12. Additional Info — Request-Handling Internals (Learning Reference)

*This section sits outside the core project design. It documents the underlying request-handling concepts (Python's GIL, Gunicorn, Docker/container sizing) that came up while reasoning through the connection-pooling and scaling deep dives above, kept here as a reference.*

### 12.1 Python's GIL & Threads
* Python's **Global Interpreter Lock (GIL)** allows only **one thread per process** to execute Python code at any given instant.
* A thread that's waiting on I/O (e.g. a database query, a network call) **releases the GIL** while it waits, letting another thread take over and run. So a single process can have several threads each mid-query against the database at once, even though only one is actively running Python code at any instant — each such thread holds its own database connection while it waits.
* Because of this, connection **pool size should roughly match the number of threads actively able to need the database at once**: too small a pool and threads queue for a free connection; too large, and the total across all servers can exceed MySQL's connection limit.

### 12.2 Gunicorn: Workers & Threads
* Each container runs one **Gunicorn** process. Gunicorn's **master process** is a lightweight supervisor: it starts workers and restarts any that die, but runs none of the actual application code itself, so it rarely fails.
* A **worker** is a full, separate copy of the Django app, running as its own OS process with its own memory and its own GIL. A **thread** runs inside a worker, sharing that worker's memory and GIL.
  * Analogy: a worker is a service counter; a thread is a person serving at that counter. One counter with one person (the default) serves one request at a time. More threads put more people at the same counter (sharing its till/memory); more workers open entirely separate counters, each with its own till.
* **By default, Gunicorn runs one worker with one thread** — one request at a time per container.
* **More workers → true parallelism:** each worker has its own GIL, so two workers can run Python code on two separate CPU cores at the same instant.
* **More threads → helps only during I/O waits:** threads in the same worker share one GIL, so extra threads don't add CPU throughput, but they do let other requests proceed while one thread is blocked waiting on Redis/MySQL. This is Gunicorn's `gthread` worker type.
* **A crashed worker does not take down the container:** Gunicorn's master process detects the crash and starts a replacement worker; other workers in the same container keep serving requests throughout.
* **Sizing rule of thumb:** workers ≈ `(2 × CPU cores) + 1`, each costing roughly 100–300 MB of memory; threads per worker ≈ 2–4 (up to 8) for an I/O-bound app like this one, capped by the database connection-pool limit.

### 12.3 Why This App Is I/O-Bound (and What That Means for Sizing)
* **CPU-heavy work** (image/video processing, ML inference, encryption, heavy data crunching) keeps a core continuously busy computing.
* **I/O-bound work** spends most of its time waiting on something external — a database query, a cache lookup, a network call.
* This URL shortener is almost entirely **I/O-bound**: each request does a quick Redis/MySQL lookup and returns a small redirect, with negligible actual computation. That's why it's fine, and even preferable, to run **more workers/threads than CPU cores** — most of them are waiting, not computing, at any given instant.

### 12.4 Docker/Container CPU & Memory Sizing
* Without explicit limits, all containers on a machine share its full CPU and memory pool, and the OS schedules time to whichever container needs it at that moment.
* **Production best practice is to set per-container CPU and memory limits** (e.g. via Kubernetes or ECS resource requests/limits), so one misbehaving container can't starve the others, and overall capacity stays predictable.
* CPU can be allocated in whole or fractional cores (e.g. `2.5` cores); it governs computing throughput. Memory is a separate limit governing how much data a container can hold in memory at once.
* A core does **not** need to be dedicated to a single worker — many workers/containers can share a core, with the OS switching between them rapidly; what matters is how busy (CPU-bound vs. I/O-bound) that work actually is.

### 12.5 Container Topology: More Small Containers vs. Fewer Larger Ones
For a fixed amount of total CPU/memory (e.g. 8 cores), running many small containers (e.g. six, one worker each) versus fewer larger ones (e.g. three, two workers each) are both valid; the trade-offs are minor at this project's scale:
* **More, smaller containers:** simpler per-container logs/debugging (each container's logs come from just one worker); smaller blast radius if one container is lost; slightly more fixed overhead per container (Gunicorn master, Python runtime, base image — typically tens of MB, not hundreds).
* **Fewer, larger containers:** can share preloaded application memory across workers in the same container (Gunicorn's preload option), so memory overhead is somewhat lower; a second worker in the same container can keep serving other requests while the first is stuck on a slow one (the slow request itself isn't made faster — just isolated from blocking everything else behind it).
* At this project's traffic levels, the choice doesn't materially matter — six single-worker containers is a perfectly reasonable, simple default.


# URL Shortener — 40-Minute LLD Discussion

Only what fits in the round. Everything else is an answer to a follow-up question (section 6). Sections 1 to 3 and 5 are walked through so far; 4 and 6 are still to do.

| Time | Section |
|---|---|
| 0–5 | 1. Requirements + out-of-scope |
| 5–8 | 2. Entities + relationships |
| 8–20 | 3. Class design |
| 20–30 | 4. Pseudo-code + trace |
| 30–33 | 5. Concurrency |
| 33–40 | 6. Patterns, SOLID, extensions |

## 1. Requirements (0–5 min)

**Questions to ask the interviewer:**

- Custom aliases? Expiry? Delete? Click tracking?
- What happens with a taken alias, an expired link, a deleted link?
- Who can delete a link?

**Requirements to write on the board:**

```
1. Create a short link for a long URL, with optional custom alias and expiry.
2. Generate a unique code when no alias is given.
3. Resolve a code to its long URL; count a click on each successful resolve.
4. The owner can delete a link; deleting twice is harmless.
5. Expired or deleted links don't resolve.
6. Reject: invalid URL, invalid or taken alias, past expiry, non-owner delete.
```

**Out of scope:**

```
- Authentication (we receive owner_id)
- Database, caching, multiple servers
- Updating a link
- Detailed analytics (events, referrer, history)
```

**Decisions to say out loud:**

- Generated codes: counter starting at **62⁶**, Base62 → **at least 7 characters**. 62⁶ is the first number that needs 7 characters, so no code is ever shorter.
- A custom alias simply becomes the code. It is not a separate field.
- Aliases: 4–30 chars, `[A-Za-z0-9_-]`, not reserved (`api`, `admin`, `health`, `login`), and **not purely alphanumeric strings of 7 or more characters**, so they can never clash with a generated code. A reserved `s_` prefix for generated codes is an alternative namespace design for a future version.
- Codes are **never reused**, even after delete or expiry.
- Non-owner delete → **not found** (doesn't reveal that the link exists).
- Same long URL twice → a new code each time.
- Expiry must be in the future.
- Click tracking is only a count per link.

In this step you only state the decisions. The how comes in class design and pseudo-code.

## 2. Entities and relationships (5–8 min)

**How to find them:** read the requirements and pull out the nouns: link, code, owner, expiry, click count. Then filter. If a thing has changing state or enforces rules, it becomes a class. If it is just information about something else, it is a field. Owner, expiry and click count are fields on the link.

```
Entities:
- URLMappingService    orchestrator (service): runs create / resolve / delete
- URLMapping       the URL mapping (model): owns its lifecycle (expiry, deleted, owner, clicks)
- ShortCodeGenerator   produces unique codes (interface, counter implementation)
- LinkRepository  holds the links (interface, in-memory implementation)
```

The service does not come from the nouns. It comes from asking who runs the workflow. The repository comes from asking who stores and finds links.

**Light class diagram (draw this, about 2 minutes):**

```
┌────────────────────────────────────────────┐
│ URLMappingService (service)                │
├────────────────────────────────────────────┤
│ - repo: LinkRepository                     │
│ - generator: ShortCodeGenerator            │
│ - reserved: Set<string>                    │
├────────────────────────────────────────────┤
│ + create(ownerId, longUrl, alias?,         │
│          expiresAt?) -> URLMapping         │
│ + resolve(code) -> string                  │
│ + delete(ownerId, code)                    │
│ + getClickCount(ownerId, code) -> int      │
└────────────────────────────────────────────┘
     │ uses 1                    │ uses 1
     ▼                           ▼
┌───────────────────────────┐   ┌────────────────────────────┐
│ <<interface>>             │   │ <<interface>>              │
│ LinkRepository            │   │ ShortCodeGenerator         │
├───────────────────────────┤   ├────────────────────────────┤
│ + addIfAbsent(link)       │   │ + next() -> string         │
│     -> bool               │   └────────────────────────────┘
│ + get(code)               │        ▲ implements
│     -> URLMapping?        │   ┌────────────────────────────┐
└───────────────────────────┘   │ CounterShortCodeGenerator  │
     ▲ implements               │ - counter = 62^6           │
┌───────────────────────────┐   │ + next() -> string         │
│ InMemoryLinkRepo          │   └────────────────────────────┘
│ - links: Map              │   
│ - lock                    │   
└───────────────────────────┘   
     │ holds 0..*               
     ▼                          
┌───────────────────────────┐   
│ URLMapping (model)        │   
│ - code, longUrl, ownerId  │   
│ - createdAt, expiresAt?   │   
│ - deleted, clickCount     │   
│ - lock                    │   
│ + isActive(now)           │   
│ + recordClick()           │   
│ + delete(requesterId)     │   
│ + ensureOwnedBy(id)       │   
└───────────────────────────┘   
```

**How to read it:**

- The service uses one repository and one code generator. Both are interfaces, so they can be swapped.
- The in-memory repository holds a dictionary from code to URLMapping. That is the "holds 0..*" arrow.
- The service does not hold links itself. A database repository can replace the in-memory one through dependency injection; mutations may additionally need explicit persistence.
- There is no controller in this LLD.

**Where rules live:**

- Workflow rules ("is this alias allowed?", "is this code taken?") → `URLMappingService`, with the repository's atomic `addIfAbsent`
- Rules about one link's state ("is it active?", "is this the owner?") → `URLMapping`

## 3. Class design (8–20 min)

```
class URLMappingService:
  - repo: LinkRepository
  - generator: ShortCodeGenerator
  - reserved: Set<string>

  + create(ownerId, longUrl, alias?, expiresAt?) -> URLMapping
  + resolve(code) -> string                       // long URL
  + delete(ownerId, code) -> void
  + getClickCount(ownerId, code) -> int

  - validateUrl(longUrl)                          // https, has host, <= 2048 chars
  - validateAlias(alias)                          // rules from section 1


class URLMapping:                                  // the URL mapping (model)
  - code: string
  - longUrl: string
  - ownerId: string
  - createdAt: time
  - expiresAt: time?
  - deleted: bool
  - clickCount: int
  - lock

  + isActive(now) -> bool                         // not deleted and not expired
  + recordClick() -> void                         // atomic
  + delete(requesterId) -> void                   // checks owner; idempotent
  + ensureOwnedBy(requesterId) -> void            // non-owner -> LinkNotFound


interface LinkRepository:
  + addIfAbsent(link) -> bool                     // atomic claim of the code
  + get(code) -> URLMapping?

class InMemoryLinkRepo implements LinkRepository:
  - links: Map<code, URLMapping>
  - lock
  + addIfAbsent(link)                             // check and insert under one lock
  + get(code)


interface ShortCodeGenerator:
  + next() -> string

class CounterShortCodeGenerator implements ShortCodeGenerator:
  - counter = 62^6
  + next() -> string                              // base62(counter), then counter++ under a lock
```

**Errors:** one plain base class `URLShortenerError` that extends Exception, with nothing inside. Five errors extend it, so a caller can catch them all in one place:

```
InvalidUrl, InvalidAlias, InvalidExpiry, AliasTaken, LinkNotFound
```

The service raises them: the first four in `create`, `LinkNotFound` in `resolve`, `delete` and `getClickCount`. Expired links also raise `LinkNotFound` on resolve.

**Why `ShortCodeGenerator` is an interface:** making codes is the one part likely to change (random codes, a hash) and the one to fake in tests. The service just says "give me a code" and does not care how.

**Why `LinkRepository` is an interface:** storage is the other part likely to change. The in-memory version holds a dictionary; a database version replaces it and the service does not change.

**Created at startup:** `main` (or the test) builds the generator and the repository once and passes them into the service constructor. Every request shares those same objects, so there is one counter. That is why the increment needs a lock. It is not a Singleton, it is just built once.

## 4. Pseudo-code and trace (20–30 min)

Written method by method. `create` and `resolve` sit in the service. `delete` sits in the URL mapping (`URLMapping`).

```
── In URLMappingService (service) ─────────────────────────

create(ownerId, longUrl, alias, expiresAt)
    validateUrl(longUrl)                    // else InvalidUrl
    if expiresAt != null and expiresAt <= now
        throw InvalidExpiry

    if alias != null
        validateAlias(alias)                // else InvalidAlias
        code = alias
    else
        code = generator.next()

    link = new URLMapping(code, longUrl, ownerId, now, expiresAt)
    if !repo.addIfAbsent(link)              // atomic claim
        throw AliasTaken
    return link

resolve(code)
    link = repo.get(code)
    if link == null
        throw LinkNotFound
    with link.lock:
        if !link.isActive(now)
            throw LinkNotFound
        link.recordClick()
        return link.longUrl

delete(ownerId, code)
    link = repo.get(code)
    if link == null
        throw LinkNotFound
    link.delete(ownerId)

getClickCount(ownerId, code)
    link = repo.get(code)
    if link == null
        throw LinkNotFound
    with link.lock:
        link.ensureOwnedBy(ownerId)
        return link.clickCount


── In URLMapping (URL mapping) ─────────────────────

delete(requesterId)
    with lock:
        ensureOwnedBy(requesterId)
        deleted = true                      // safe to repeat
```

**How a click is counted:** each `URLMapping` object has its own `clickCount`, starting at 0. The repository's dictionary holds those objects. `resolve` gets the object with `repo.get(code)`, then `recordClick()` adds one to that object's own count. Async click recording is only an extension answer.

**Trace:**

```
start: counter = 62^6, repo empty

create(u1, "https://a.com")
  -> code "1000000", stored, clicks 0

resolve("1000000")
  -> active, clicks 1, returns "https://a.com"

create(u2, "https://b.com", alias "my-link")
  -> stored under "my-link"

create(u3, "https://c.com", alias "my-link")
  -> addIfAbsent fails -> AliasTaken

create(u3, "https://c.com", alias "abc1234")
  -> 7 or more alphanumeric chars -> InvalidAlias

delete(u2, "1000000")  -> not the owner -> LinkNotFound
delete(u1, "1000000")  -> deleted = true
delete(u1, "1000000")  -> still deleted, no error
resolve("1000000")     -> not active -> LinkNotFound
```

**Status:** all six sections are written. Steps 1 to 3 were walked through fully, and step 5 (concurrency) was walked through in detail, including the final lock design and the async click extension. Steps 4 and 6 still need a walkthrough.

## 5. Concurrency (30–33 min)

| Shared state | Problem | Fix |
|---|---|---|
| `counter` in `CounterShortCodeGenerator` | Two threads get the same number | Make `next()` atomic (lock around read + increment, or an atomic counter) |
| `links` map inside `InMemoryLinkRepo` | Two requests both see an alias as free, then both insert | No check-then-insert. `addIfAbsent` does the check and the insert under one lock (or `putIfAbsent` on a concurrent map) |
| `clickCount` and `deleted` in `URLMapping` | Lost increments or resolve/delete race | Same per-mapping lock |

**Line to say:** "Every check-then-act on shared state is a single atomic operation. Locks stay small and nothing holds two locks at once, so there's no deadlock."

## Locks — three independent lock types

- `CounterShortCodeGenerator.next()` — lock around read and increment.
- `InMemoryLinkRepo.addIfAbsent()` — lock around check and insert. Use the same repository lock for `get` if the map does not support concurrent reads.
- `URLMapping` — one lock per mapping protects active-state checking, click counting and deletion. `getClickCount` checks ownership under that lock. `recordClick` is called with the mapping lock already held.

Different mappings can be resolved concurrently. No repository lock is held while acquiring a mapping lock.

## Making click counting async (future extension)

A queue and background worker can update click counts after a successful resolve. The resolve and delete ordering still needs the mapping lock. Counts become eventually consistent; synchronous counting remains the current design.

## 6. Patterns, SOLID, extensions (33–40 min)

### Patterns

- **Used: Strategy** (`ShortCodeGenerator`). Swap counter → random → hash without touching `URLMappingService`.
- **Used: Repository** (`LinkRepository`). Swap in-memory → database through the interface; persistence of mutations must be handled.
- **Not used: Factory, Singleton, Observer.** Nothing needs them at this scope. (Say it; it's a seniority signal.)

### SOLID, one line each

- **S:** `URLMappingService` coordinates, `URLMapping` owns its state, `ShortCodeGenerator` makes codes, `LinkRepository` stores them.
- **O:** new code algorithms or storage implementations are new classes; the service depends on interfaces.
- **L:** any `ShortCodeGenerator` must return unique codes, and any `LinkRepository` must make `addIfAbsent` atomic. The rest of the code relies on that.
- **I:** `ShortCodeGenerator` has one method, `LinkRepository` has two.
- **D:** `URLMappingService` depends on the `ShortCodeGenerator` and `LinkRepository` interfaces, injected through the constructor.

### "What if" answers

| Interviewer asks | Answer |
|---|---|
| Codes are guessable | Scramble the counter value with a reversible one-to-one function before Base62, or use random codes and retry on collision. `addIfAbsent` still guarantees uniqueness |
| Detailed analytics | Add a `ClickEvent` (time, referrer, country). `resolve` notifies a `ClickListener` interface (Observer) so analytics never slows down or breaks the redirect |
| Make click counting async | `resolve` publishes a click event to a queue and returns right away. A worker updates the count later. Say the trade-off: the count becomes eventually consistent |
| Swap storage | Write a `DatabaseLinkRepo` that implements `LinkRepository`. Mutations may require explicit persistence |
| Multiple servers | Counter and uniqueness move to shared storage behind the same interfaces; the classes don't change |
| Update a link | `URLMapping.update(requesterId, longUrl?, expiresAt?)`: checks owner, refuses if deleted, validates expiry |
| Choose the algorithm per request | `generate(ctx)`, with a map of generator type → instance built once at startup |
| Custom domains | Add `domain` to `URLMapping`; uniqueness becomes `(domain, code)` |
| Expired links pile up | They never resolve anyway; a background cleanup can archive them, but codes are still never reused |
| What would the tables look like? | One table: `short_links(code PK, long_url, owner_id, created_at, expires_at NULL, deleted BOOL, click_count BIGINT)`, plus an index on `owner_id`. The primary key on `code` does what `addIfAbsent` does in memory. A one-row `counters(name PK, value)` table if the counter moves to the DB |

**Which class absorbs each change:**

- New code algorithm → a new `ShortCodeGenerator` implementation
- Storage or multiple servers → a new `LinkRepository` implementation
- Analytics → a `ClickListener` that `URLMappingService` notifies in `resolve`
- Updates, custom domains → `URLMapping` (new state + one method)


## Machine Coding

This folder contains a from-scratch LLD implementation of a URL shortener, built as machine-coding interview practice.

```
machine-coding/
├── exceptions.py        # Custom exception hierarchy (URLShortenerError base)
├── models.py             # URLMapping domain model
├── generator.py           # ShortCodeGenerator interface + Base62 implementation
├── repository.py          # LinkRepository interface + in-memory implementation
├── service.py             # URLMappingService — core business logic
├── main.py                # Demo script covering all use cases
└── main_with_thread.py    # Concurrency test (race on custom alias creation)
```

**Design highlights:**
- Strategy pattern for short-code generation, Repository pattern for storage
- Per-link lock, per-repository lock, and per-generator-counter lock for thread safety
- Strong consistency on writes (alias creation is race-proof, verified under 100 concurrent threads), eventual consistency accepted on reads

Run `python3 main.py` for the demo, or `python3 main_with_thread.py` to see the concurrency test.

See the [`machine-coding/`](./machine-coding) folder for the actual code.

## Production Project

The [`backend/`](./backend) folder holds the production-style version of this design, built with FastAPI, MySQL, Redis, RabbitMQ and Celery. The [`frontend/`](./frontend) folder holds the React website that uses it.

See [prod-project.md](./prod-project.md) for how it works: startup and shutdown, the click flow, and the event loop.

## Design Decisions

### Redis cache TTL: 3 days (revised after discussion)

**Decision:** The final TTL for a cached redirect is **3 days**, replacing the earlier value of 30 seconds. A link that expires sooner is cached only until its own expiry.

**Rationale:**

- The application removes the Redis entry whenever a link is updated or deleted, after the database write succeeds. Freshness therefore does not depend mainly on the TTL.
- A 30-second TTL sent repeat visits back to MySQL far more often than necessary in a read-heavy system.
- The TTL clears out links that are no longer read. LRU eviction remains the limit when Redis memory is full.

**Accepted risk:** If removing the entry fails, or a concurrent read caches the old value just after an update, Redis can serve the old destination, including that of a deleted link, for **up to 3 days**. This is longer than the brief staleness described in the HLD. A failed removal is logged as an **error** with the short code, so the fault can be investigated and fixed. The concurrent-read case does not fail, so it is not logged. Alerting on these errors is not yet set up.

## Run the FastAPI app

**Docker** — start Docker Desktop, then run this from the repository root.

```sh
./start.sh
```

The script creates `.env` from the example if needed, generates a missing JWT secret, builds the image, starts MySQL, Redis and RabbitMQ, applies migrations, and starts Uvicorn and the click worker. Open [API docs](http://127.0.0.1:8000/docs) when the command finishes. Run `docker compose logs -f api worker` to follow logs or `docker compose down` to stop the stack. MySQL and RabbitMQ data persist across restarts.

**Run Python on the host** — use Python 3.11 or newer and a fresh virtual environment. When connecting to the local Compose MySQL instance, set `export MYSQL_ALLOW_PUBLIC_KEY_RETRIEVAL=true` in each terminal that runs the API, worker, or migration. This allows the driver to fetch the MySQL public key during authentication. Use verified TLS or a pinned key for remote databases.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r backend/requirements.txt
cp -n .env.example .env
```

Set `JWT_SECRET` in `.env` once. Generate a value with `python -c 'import secrets; print(secrets.token_urlsafe(48))'`. Keep the same secret across API workers so they can verify each other's tokens.

With Docker running, start the local services and migrate the database.

```sh
docker compose up -d --wait mysql redis rabbitmq
cd backend
python -m alembic upgrade head
```

Run the remaining commands from the `backend/` folder. Start the click worker in a second terminal with the virtual environment active.

```sh
python -m celery -A app.celery_app:celery worker --loglevel=INFO --concurrency=1
```

**Local development** uses one Uvicorn process that reloads when files in `backend/app/` change.

```sh
python -m uvicorn app.main:app --reload --reload-dir app --no-access-log
```

**Production** uses Gunicorn with two Uvicorn workers by default. The Docker image starts this way unless its command is overridden, as `compose.yaml` does for local development.

```sh
python -m gunicorn app.main:app -k uvicorn_worker.UvicornWorker --workers "${WEB_CONCURRENCY:-2}" --bind "${GUNICORN_BIND:-127.0.0.1:8000}"
```

Set `WEB_CONCURRENCY` and `GUNICORN_BIND` in the shell to override the production defaults.

Open [API docs](http://127.0.0.1:8000/docs) or run `curl http://127.0.0.1:8000/health` in another terminal. The health endpoint returns `{"status":"ok"}` when the API is running. It checks only the API process. Set `LOG_LEVEL` in `.env` to control JSON logging.

The example credentials are for local development.

### Run the frontend

Start the backend first, then run these commands from the repository root. They need Node.js 22.12 or newer.

```sh
cd frontend
npm install
npm run dev
```

Open [http://localhost:5173](http://localhost:5173). The Vite development server passes `/api` requests to the backend at `http://127.0.0.1:8000`. Set `API_URL` in the shell to use a different address.

### Run the tests

With Docker running and the virtual environment active, run these commands from the `backend/` folder.

```sh
python -m pip install -r requirements-dev.txt
python -m pytest
```

The tests start a temporary copy of the whole app with its own database, then remove it. They do not touch the running stack or its data.

### Try the API

1. Register with `POST /api/v1/user` using JSON fields `email`, `password` (8–256 characters) and optional `name`.
2. Log in with `POST /api/v1/auth/login` using form fields `username` (your email) and `password`. The access token lasts one hour.
3. Send `Authorization: Bearer <access_token>` with `POST /api/v1/url` and a JSON body such as `{"long_url":"https://example.com"}`. The long URL must use `https`, have a hostname and be at most 2048 characters. The response contains `short_url`. You can also send `alias`, a name of your own for the link, and `expires_at`, a future time with a timezone such as `2030-01-31T18:00:00Z`. An alias is 4–30 letters, digits, `-` or `_`. One with 7 or more characters needs a `-` or `_`, and reserved names such as `docs` are rejected.
4. Visit the short URL for a 302 redirect. Use the same bearer token with `PATCH` or `PUT /api/v1/url/{short_code}` to change the destination, or `DELETE /api/v1/url/{short_code}` to soft-delete the link.
5. Get a link's click count with `GET /api/v1/url/{short_code}/clicks`, using the owner's token. New clicks can take about 10 seconds to appear. Deleted and expired links keep their count. Add `?page=1` to also get each click's time, country, device type and referrer, 10 per page and newest first. `time_zone` names the zone of the times, which is `UTC`.
6. List your links with `GET /api/v1/url?page=1`, 10 per page and newest first. The response has `items` (each with its click count), `page`, `page_size`, `total` and `total_clicks`. Add `include_deleted=true` to include soft-deleted links.

The worker flushes clicks after 1,000 events or 10 seconds. A trusted gateway can supply a two-letter `X-Country-Code` header. Without it, country is empty. Redis entries expire after 3 days, or sooner when the link itself expires. A failed cache invalidation can leave a stale redirect until expiry.

## Knowledge Points

General concepts that came up while discussing the project. For how the app itself works, see [prod-project.md](./prod-project.md).

**Python**

- Plain Python runs your code line by line on one thread, so a slow call makes everything after it wait.
- The GIL lets only one thread run Python code at a time. A thread waiting on the network or a database releases it, so threads still help with blocking calls.

**asyncio**

- An event loop runs on one thread. It can switch to another task only when the running task has to wait at an `await`.
- Calling an `async` function without `await` does not run it. It returns a coroutine object, and Python warns if it is never awaited.
- `await` is allowed only inside an `async` function.
- `asyncio.run()` lets a synchronous function run an async function and wait until it finishes. It raises an error if an event loop is already running in that thread.

**Servers**

- A web server such as Nginx accepts HTTP requests, serves static files and forwards other requests. It can also balance load.
- An application server such as Uvicorn runs your application code and produces the response.

**Storage**

- MySQL in Docker keeps its data in a Docker volume. On a Mac, it can grow only up to Docker's disk size limit.
- With standard RDS for MySQL you pay for the storage you allocate. Storage autoscaling can increase it up to a limit you set.

**Pydantic**

Pydantic is a separate library that FastAPI is built on and installs with it. This project uses it for three things:

- **Validating requests:** it checks incoming data against the declared types, converts values where it safely can and raises an error otherwise.
- **Loading settings:** `pydantic-settings` reads values, including secrets, from environment variables or the `.env` file, validates them and provides them to the code. Kubernetes secrets passed as environment variables are read the same way.
- **Hiding secrets:** a field declared as `SecretStr` prints as asterisks. The real value is returned only by `get_secret_value()`.
