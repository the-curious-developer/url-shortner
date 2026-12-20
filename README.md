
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



# URL Shortener — Low-Level Design

### Complete LLD interview flow

| Step | Heading | What to do |
|---|---|---|
| 1 | Understand the problem | Clarify the objective, scope, actors and primary operations before proposing a design. |
| 2 | Requirement gathering | Establish functional requirements, important non-functional requirements and constraints. |
| 3 | Identify entities and domain models | Identify the business objects, their attributes, relationships and lifecycles. |
| 4 | Define class responsibilities | Identify the classes and assign each a clear responsibility. |
| 5 | Design relationships and interfaces | Establish object relationships, dependencies and necessary abstractions. |
| 6 | Define API and method signatures | Define external APIs and internal class contracts, including input, output and important errors. |
| 7 | Design object interactions | Walk through important use cases and how the objects collaborate. |
| 8 | Edge Cases, Trade-offs, Concurrency, and Future Enhancements | Challenge the design with failures, simultaneous requests, correctness concerns, trade-offs and future enhancements. |
| 9 | Apply design principles and patterns | Evaluate SOLID, extensibility and justified design patterns. |
| 10 | Machine coding / implementation | Implement the agreed design, wire dependencies and test the behavior. |

## URL Shortener: actual interview design

### 1. Understand the problem — Completed

Design a URL Shortener that allows users to create a short URL pointing to an original long URL. When someone accesses the short URL, the system resolves the short code and redirects them to the original URL if the mapping is valid.

The problem also includes managing the link's lifecycle and recording click information.

**Interview scope**

- Focus on low-level, object-oriented design rather than a full distributed-system architecture.
- Discuss the important domain entities, class boundaries, dependencies, and business contracts.
- The user service, authentication/login internals, and all user-related classes are out of scope; we only use the user ID where needed.
- With a one-hour interview limit, prioritize service contracts. Keep controller and repository method details at a higher level unless an important correctness issue requires closer discussion.

### 2. Requirement gathering — Completed

#### Functional requirements

| Requirement | Discussed behavior |
|---|---|
| Create a short URL | Authenticated users can create a short URL from an original long URL. |
| Generate a short code | Provide a generated code if a custom alias is not supplied. |
| Custom aliases | Support optional user-provided aliases; reject an alias that is already taken. |
| Resolve a short URL | Find the mapping using the short code and redirect to the original URL. |
| Expiry | Support an optional expiry date; creation with a past expiry must fail. Expired links must not redirect. |
| Update a mapping | Allow the owner to change the target URL or expiry. |
| Soft-delete a mapping | Mark it deleted rather than physically removing it. A deleted link must not redirect and returns not found (404). |
| Track clicks | Only successful redirects generate click events. Store source, referrer, country and the server-generated click timestamp. |
| View click history | Retrieve the click-event history and total number of clicks for a link. The external analytics discussion included the first 10 entries and pagination. |
| Ownership | Verify the requesting user's identity against the mapping owner before update or deletion. |

#### Non-functional requirements

- **Availability (reads):** Prioritize high availability for URL resolution/read operations.
- **Latency:** Redirects should be fast.
- **Consistency (writes):** Accept eventual consistency for writes; an updated mapping may take a few seconds to propagate, during which reads may still redirect to the previous destination.
- **Uniqueness:** A taken alias must be rejected; code uniqueness is required. The detailed mechanism and its interaction with eventual consistency are to be validated when discussing concurrency.
- **Maintainability:** Use clear responsibilities and dependency boundaries so that persistence can change without forcing changes to the service layer.
- **Extensibility:** The design should remain modular, without unnecessary abstractions.

#### Scope boundary

User management and the internals of the user service are not part of this design. We use the user's ID where ownership is needed. Analytics is limited to basic click history and total count; richer analytics are out of scope. The generation strategy is Base62 encoding of an allocated numeric ID (steps 4–7). Detailed implementation and failure handling remain pending.

**Outcome:** The system behavior and the important business constraints are established.

### 3. Identify entities and domain models — Completed

The two core domain entities identified are **URLMapping** and **ClickEvent**.

A user is referenced through an ID; we are not designing a separate User entity or user service in this interview.

#### URLMapping

Represents the association between a short code and the original destination, including ownership and lifecycle information.

| Attribute / concept | Purpose |
|---|---|
| ID | Identifies an individual URL mapping. |
| Short code | The code through which a shortened URL is resolved; a custom alias can be used as the short code. |
| Long URL | Original destination. |
| Owner user ID | Identifies the user who owns the mapping. |
| Expiry | Optional point after which the mapping cannot be resolved. |
| Creation timestamp | Time the mapping was created. |
| Deletion status | Represents a soft-deleted mapping. |

The attribute labels are readable whiteboard notation for the concepts discussed, not a finalized persistence schema or exact Python field-name specification.

#### ClickEvent

Represents an individual recorded access to a short URL.

| Attribute / concept | Purpose |
|---|---|
| URLMapping reference | Identifies the URL mapping to which the event belongs. |
| Source | Source information associated with the click. |
| Referrer | Referrer information associated with the click. |
| Country | Country of origin. |
| Click timestamp | Event time, generated on the server. |

Click events are **append-only**. We discussed creating and retrieving them, not updating or deleting them.

#### Domain relationship diagram

```text
+-------------------------+              +-------------------------+
|        URLMapping       |              |        ClickEvent       |
+-------------------------+              +-------------------------+
| id                      | 1       0..* | mapping reference       |
| short code / alias      |--------------| source                  |
| long URL                |              | referrer                |
| owner user ID           |              | country                 |
| expiry (optional)       |              | click timestamp         |
| creation timestamp      |              +-------------------------+
| deletion status         |
+-------------------------+
```

- One URLMapping can have zero or many ClickEvents.
- Each ClickEvent belongs to exactly one URLMapping.
- A newly created mapping may have no clicks.

This is a domain-level relationship diagram. Controller, service and repository classes are not domain entities.

**Outcome:** We know the business objects and their association before designing the application classes.

### 4. Define class responsibilities — Completed

We chose the controller–service–repository structure as a familiar application architecture, while keeping the domain entities distinct from the classes that operate on them.

#### URLMappingController

- Receives the requests concerning URL mappings.
- Extracts request parameters and the relevant user context.
- Performs HTTP/request-level handling and forwards inputs to URLMappingService.
- Converts service outcomes into HTTP responses, including redirect responses where applicable.
- Does not own short-code generation or persistence logic.

#### URLMappingService

Owns the URL mapping business operations:

- Create a short URL, using an optional custom alias and expiry.
- Resolve a short code to a valid mapping.
- Validate URL and expiry inputs.
- Enforce the owner check for update and soft deletion.
- Update the target URL or expiry.
- Soft-delete a mapping with idempotent behavior.
- Coordinate with the repository abstraction and delegate generated codes to ShortCodeGenerator.

#### Helper / utility classes

**ShortCodeGenerator**
- Coordinates short-code generation: obtains a unique numeric ID from CounterRepository, delegates encoding to Base62Converter, and returns the resulting string.
- Does not implement database access or the encoding algorithm itself.
- URLMappingService calls this helper only when no custom alias is supplied.

**Base62Converter**
- Pure conversion helper: converts a nonnegative integer into a Base62 string using a fixed alphanumeric alphabet.
- No database dependency or counter management. Encoding is deterministic and does not itself allocate unique IDs.

#### CounterRepository

- Repository interface responsible for allocating unique numeric IDs through one atomic operation, not separate reads and writes.
- InMemoryCounterRepository uses a dictionary-backed counter for machine coding; use a shared instance within the process.
- A future DatabaseCounterRepository can allocate IDs using an atomic counter update or reserve disjoint batches (e.g. 1,000 IDs) for local consumption. Detailed locking, thread safety and range management are deferred to step 8.

#### URLMappingRepository

- Encapsulates data access related to URLMapping.
- Allows the service to store, retrieve and modify mappings without knowing the database implementation.
- Exposes a repository interface; the concrete implementation deals with persistence.

#### ClickEventService

- Creates individual click events with server-generated timestamps.
- Retrieves click-event history and total count.
- Works with the ClickEventRepository abstraction.
- Does not expose update or delete operations for append-only events.

#### ClickEventRepository

- Encapsulates persistence and retrieval of click events.
- Keeps storage-specific details outside the service.

#### Analytics controller

- Handles external requests for click history/analytics.
- Calls ClickEventService and translates the result into the external response.
- There is no public click-event creation controller: recording a click is an internal consequence of accessing a short URL.

#### Router

Routes HTTP requests to the appropriate controller. Routing is not where the domain business logic belongs.

**Whiteboard — layer responsibilities**

```text
+--------------------------------+
|             Router             |
+--------------------------------+
| Match HTTP request             |
+--------------------------------+
                 |
                 v
+--------------------------------+
|           Controller           |
+--------------------------------+
| HTTP input / output            |
+--------------------------------+
                 |
                 v
+--------------------------------+
|            Service             |
+--------------------------------+
| Business logic                 |
+--------------------------------+
                 |
                 v
+--------------------------------+
|           Repository           |
+--------------------------------+
| Data access                    |
+--------------------------------+
```

**Whiteboard — concrete class responsibilities and dependencies**

```text
Router
  |---> URLMappingController
  |       +---> URLMappingService
  |               |---> URLMappingRepository <<interface>>
  |               |       <--- implements: Concrete mapping repository
  |               +---> ShortCodeGenerator
  |                       |  create_short_code() -> str
  |                       |---> CounterRepository <<interface>>
  |                       |       get_next_id() -> int
  |                       |       <--- implements: InMemoryCounterRepository (dictionary)
  |                       |       <--- implements: DatabaseCounterRepository (future)
  |                       +---> Base62Converter
  |                               convert_to_base62(number: int) -> str
  +---> Analytics controller
          +---> ClickEventService
                  +---> ClickEventRepository <<interface>>
                          <--- implements: Concrete click repository
```

**Outcome:** Each class has a defined role; the controllers are thin and the business rules live in the services.

### 5. Design relationships and interfaces — Completed

#### Application-level class dependencies

```text
Router
  |---> URLMappingController
  |       +---> URLMappingService
  |               |---> URLMappingRepository <<interface>>
  |               |       <--- implements: Concrete mapping repository
  |               +---> ShortCodeGenerator
  |                       |  create_short_code() -> str
  |                       |---> CounterRepository <<interface>>
  |                       |       get_next_id() -> int
  |                       |       <--- implements: InMemoryCounterRepository (dictionary)
  |                       |       <--- implements: DatabaseCounterRepository (future)
  |                       +---> Base62Converter
  |                               convert_to_base62(number: int) -> str
  +---> Analytics controller
          +---> ClickEventService
                  +---> ClickEventRepository <<interface>>
                          <--- implements: Concrete click repository

Behavioral link (not a call sequence):
[Successful URL resolution] -- triggers --> [Click event recording]
The collaborating call sequence is documented in step 7.
```

The repository boxes are interface contracts. Concrete repository names are descriptive placeholders; we have not selected the storage implementation.

#### Short-code generation dependencies

```text
URLMappingService
  |---> URLMappingRepository (interface)
  |
  +---> ShortCodeGenerator (helper)
          |---> CounterRepository (interface)
          |       ^-- InMemoryCounterRepository (dictionary)
          |       ^-- DatabaseCounterRepository (future)
          +---> Base62Converter (helper)
```

Base62 was chosen for compact, URL-friendly, deterministic encoding of unique numeric IDs. The generator coordinates both dependencies; the converter remains independent of persistence. Sequential codes are predictable, and custom aliases can still conflict with generated codes.

#### Interface decision

The interfaces we identified for this design are:

- **URLMappingRepository**
- **ClickEventRepository**
- **CounterRepository**

Services depend on these abstractions rather than concrete storage classes. This decouples business logic from persistence and allows repository implementations to be substituted for testing or different storage mechanisms.

We did not introduce controller or service interfaces merely to demonstrate a design pattern.

#### Distinguish the relationships

| Relationship | Interpretation |
|---|---|
| URLMapping → ClickEvent | Domain association, one-to-many. |
| Router → Controller | Routes to the controller. |
| URLMappingController → URLMappingService | Controller depends on the service. |
| Analytics controller → ClickEventService | Analytics controller depends on the service. |
| URLMappingService → URLMappingRepository | Service depends on a repository interface. |
| ClickEventService → ClickEventRepository | Service depends on a repository interface. |
| URLMappingService → ShortCodeGenerator | Delegates generated short codes. |
| ShortCodeGenerator → CounterRepository | Allocates a unique numeric ID. |
| ShortCodeGenerator → Base62Converter | Delegates encoding. |
| Concrete repository → Repository interface | Concrete implementation realizes the interface. |

Successful URL resolution triggers click recording; rejected resolutions do not generate click events. Step 7 establishes asynchronous click recording for valid resolutions.

**Outcome:** We have established model associations, layer dependencies and the three repository interfaces.

### 6. Define API and method signatures — Completed (agreed interview scope)

We discussed the public API operations and the internal service-level contracts. At this stage, the important issue is the business boundary: inputs, outputs and expected business behavior. We intentionally did not exhaustively specify controller and repository methods within the one-hour interview.

#### A. External API operations

| HTTP operation | Input | Successful behavior |
|---|---|---|
| POST — Create URL | Long URL, optional custom alias, optional expiry | Returns a newly created shortened URL. |
| GET — Resolve URL | Short code | Redirects to the original URL if the mapping is active. |
| PATCH — Update URL | Short code, allowed changes, authenticated owner context | Updates the mapping. |
| DELETE — Soft-delete URL | Short code, authenticated owner context | Marks the mapping deleted; repeated deletion is harmless. |
| GET — Click analytics/history | Short code; pagination for external history | Returns total clicks and a page of events (first 10 entries discussed). |

Operation names and HTTP verbs capture our discussed API behavior. The exact route strings and naming conventions are not asserted as finalized interview decisions.

#### B. URLMappingService — internal method contracts

The following is whiteboard-style method-contract notation, not final Python code. Names for URLMapping operations are descriptive; exact input classes and unconfirmed return types are intentionally not invented.

```text
URLMappingService
  createShortURL(long_url, expiry?, custom_alias?) -> URLMapping
      [authenticated owner context; exact passing convention not finalized]
  resolveShortURL(short_code, click_metadata) -> URLMapping
  updateURLMapping(short_code, owner_user_id, allowed_changes) -> URLMapping
      [allowed changes: target URL or expiry]
  softDeleteURLMapping(short_code, owner_user_id) -> return type not finalized

ClickEventService
  createClickEvent(short_code, source, referrer, country) -> return type not finalized
      [timestamp generated by the server]
  getClickEvent(short_code, authenticated_user_id, pagination) -> (list of ClickEvent, total count: int)
```

`?` denotes optional input. See the following individual contracts for confirmed validation and error behavior; no new error classes, parameters or pagination contract are implied.

##### 1. Create short URL

**Input:** Original long URL, optional expiry and optional custom alias; owner context is associated with the created mapping.

**Return:** A URLMapping object on success. The external controller can expose the short URL from this result.

**Discussed validation and outcomes:**

- Invalid URL, including a non-HTTPS URL under the discussed input rule → validation error.
- Expiry in the past → validation error.
- Taken custom alias → conflict.
- If no custom alias is given, a generated short code is required.
- A not-found result is not applicable to the normal create operation.

We discussed the service returning either a success result or clearly distinguishable business errors. Exact error-class definitions have not been written.

##### 2. Resolve short URL

**Input:** Short code and click metadata (source, referrer, country).

**Return:** The URLMapping object on success, enabling the controller to redirect to the long URL.

**Discussed validation and outcomes:**

- Short code not found → not-found outcome.
- Expired mapping → reject resolution.
- Soft-deleted mapping → not found (404).
- Only a successful redirect generates a click event.

Step 7 specifies validation order and non-blocking click recording; detailed reliability is deferred to step 8.

##### 3. Update URL mapping

**Input:** Short code, authenticated owner user ID and permitted changes (target URL or expiry).

**Return:** The updated URLMapping.

**Discussed validation and outcomes:**

- Check that the mapping exists.
- Check that the authenticated requester owns the mapping.
- Reject unauthorized updates.
- Apply the relevant URL and expiry rules to the changed values.

The full update-request structure has not been specified as code.

##### 4. Soft-delete URL mapping

**Input:** Short code and authenticated owner user ID.

**Behavior:**

- Check ownership.
- Mark the mapping deleted rather than physically deleting it.
- Repeated delete requests are harmless: the deletion operation is idempotent.
- A deleted link must no longer resolve.

A specific success-return type for deletion was not recorded as a finalized contract.

#### C. ClickEventService — internal method contracts

##### 1. Create click event

The operation discussed was `createClickEvent`.

**Input:**

- Short URL code.
- Source.
- Referrer.
- Country of origin.

The server supplies the event timestamp. The service creates an individual event associated with the corresponding URL mapping, only for a successful redirect. No explicit success-return type or error contract was finalized in the discussion.

##### 2. Get click event history

The operation discussed was `getClickEvent`.

**Input:** Short URL code, authenticated user ID and pagination parameters.

**Return:**

- List of ClickEvent objects.
- Total click count as a separate integer.

The external history API can present the paginated view discussed earlier. The precise internal pagination method signature has not been finalized.

No click-event update or delete methods are needed because the events are append-only.

#### D. Short-code generation — internal method contracts

```python
class ShortCodeGenerator:
    def create_short_code(self) -> str:
        pass

class Base62Converter:
    def convert_to_base62(self, number: int) -> str:
        pass

class CounterRepository:
    def get_next_id(self) -> int:
        pass
```

Whiteboard signatures only; CounterRepository is an interface, and its concrete implementations must allocate IDs atomically. ShortCodeGenerator receives its dependencies through injection. Existing external APIs and URLMappingService method signatures remain unchanged. Python snake_case is used here for the new methods; existing whiteboard names are retained.

#### Whiteboard — combined class diagram at the end of step 6

```text
Router
  |---> URLMappingController
  |       +---> URLMappingService
  |               create / resolve / update / soft-delete URL mapping
  |               |---> URLMappingRepository <<interface>>
  |               |       <--- implements: Concrete mapping repository
  |               +---> ShortCodeGenerator
  |                       |  create_short_code() -> str
  |                       |---> CounterRepository <<interface>>
  |                       |       get_next_id() -> int
  |                       |       <--- implements: InMemoryCounterRepository (dictionary)
  |                       |       <--- implements: DatabaseCounterRepository (future)
  |                       +---> Base62Converter
  |                               convert_to_base62(number: int) -> str
  +---> Analytics controller
          +---> ClickEventService
                  createClickEvent / getClickEvent
                  +---> ClickEventRepository <<interface>>
                          <--- implements: Concrete click repository

Behavioral link (not a call sequence):
[Successful URL resolution] -- triggers --> [Click event recording]
The collaborating call sequence is documented in step 7.

Domain objects and multiplicity:

+-------------------------+              +-------------------------+
|        URLMapping       |              |        ClickEvent       |
+-------------------------+              +-------------------------+
| id                      | 1       0..* | mapping reference       |
| short code / alias      |--------------| source                  |
| long URL                |              | referrer                |
| owner user ID           |              | country                 |
| expiry (optional)       |              | click timestamp         |
| creation timestamp      |              +-------------------------+
| deletion status         |
+-------------------------+
```

Short-code generation extension to the combined diagram:

```text
URLMappingService
  |---> URLMappingRepository (interface)
  |
  +---> ShortCodeGenerator (helper)
          |---> CounterRepository (interface)
          |       ^-- InMemoryCounterRepository (dictionary)
          |       ^-- DatabaseCounterRepository (future)
          +---> Base62Converter (helper)
```

This is the consolidated whiteboard design as it stands. No speculative extra interfaces, patterns, implementation details or interaction sequences have been added.

**Outcome:** Both service APIs have been discussed. With detailed controller and repository signatures deliberately deferred, we agreed that step 6 is complete for the current interview scope.

### 7. Design object interactions — Completed (agreed interview scope)

Controllers extract request data; services enforce business rules; repositories handle persistence behind interfaces.

#### A. Create short URL (updated)

```text
Client -> URLMappingController -> URLMappingService
                                      |
                                      +--> Validate URL and expiry
                                      |
                                      +--> Custom alias supplied?
                                      |      Yes: check alias via URLMappingRepository
                                      |      No: ShortCodeGenerator.create_short_code()
                                      |             |
                                      |             +--> CounterRepository.get_next_id()
                                      |             |    <- unique integer
                                      |             +--> Base62Converter.convert_to_base62(id)
                                      |                  <- Base62 string
                                      |      <- generated short code
                                      |
                                      +--> Construct URLMapping
                                      +--> URLMappingRepository (persist)
                                      |
                                      v
                              Return URLMapping to controller
```

- Controller extracts long URL, optional expiry, optional custom alias and authenticated owner context.
- Service validates HTTPS URL and expiry.
- If a custom alias is supplied, use it as the short code after checking availability; a taken alias produces a conflict.
- Otherwise call ShortCodeGenerator.create_short_code(), which obtains the next unique integer from CounterRepository and passes it to Base62Converter.convert_to_base62(). The generator returns the encoded string to the service.
- Construct and persist URLMapping through URLMappingRepository; return the mapping to the controller.
- Generated codes must also be unique in the shared alias/code namespace. Atomic uniqueness enforcement and retry behavior are pending step 8; an availability check alone is not sufficient.
- Invalid inputs produce validation errors. Allocation, encoding and persistence failure handling remain pending step 8.

#### B. Resolve short URL / redirect

```text
Client -> URLMappingController -> URLMappingService -> URLMappingRepository
                                      |
                                      | valid mapping only
                                      +-- async --> ClickEventService
                                                        |
                                                        v
                                                ClickEventRepository

Controller <--- URLMapping --- Service
     |
     +--> HTTP redirect to long URL
```

1. Controller extracts short code and click metadata (source, referrer, country) and passes plain data, not the HTTP request, to the service.
2. Service retrieves URLMapping through the repository interface.
3. Missing mapping: LinkNotFound (404).
4. Soft-deleted mapping: LinkNotFound (404).
5. Expired mapping: ExpiredLink error (exact HTTP status not finalized).
6. Valid mapping: asynchronously submit click recording and return the URLMapping to the controller.
7. Controller redirects to the original long URL without waiting for click persistence.

**Metadata boundary:** Pass a separate click metadata dictionary alongside the short code; a DTO or TypedDict was suggested as a clearer Python alternative. No new metadata field is needed on URLMapping or ClickEvent. The service forwards source, referrer and country to ClickEventService, which already has the required fields. The server generates the event timestamp.

**Failure behavior:** A valid link must redirect even if click recording or submission fails. Handle submission errors without blocking the redirect. Retry policy, event loss and delivery reliability are deferred to step 8. Rejected resolutions do not trigger click recording.

#### C. Retrieve click history

```text
Client -> AnalyticsController -> ClickEventService
                                      |
                                      +--> URLMappingRepository
                                      |    (lookup including deleted mappings)
                                      |
                                      +--> ClickEventRepository
                                           (count + paginated events)
```

- Controller passes short code, authenticated user ID and pagination parameters.
- Service retrieves the mapping and checks ownership before accessing events.
- Missing mapping or non-owner: return LinkNotFound (404), avoiding disclosure of link existence.
- Expired and soft-deleted mappings remain eligible for historical analytics by their owner.
- Use the URLMapping foreign key on ClickEvent (one-to-many).
- Repository counts all matching events and retrieves a page ordered newest first; default first page contains up to 10 events.
- Return total count separately from the paginated ClickEvent list.
- Exact pagination signature and cross-service lookup wiring are not finalized; the diagram illustrates the required data access.

#### D. Soft-delete URL mapping

```text
Client -> URLMappingController -> URLMappingService -> URLMappingRepository
                                      |
                                      +--> validate existence and ownership
                                      +--> set URLMapping.is_deleted = True
```

- Controller passes short code and authenticated user ID.
- Service looks up the mapping including previously deleted rows.
- Missing mapping or non-owner: return 404 (ownership rule carried forward in the final review).
- Already deleted: return success; deletion is idempotent.
- Expired links may also be deleted.
- For a non-deleted mapping, persist the deletion flag on URLMapping, not ClickEvent.
- Preserve all historical click events and owner access to analytics.
- Exact HTTP success status and return type remain unspecified.

#### E. Update URL mapping

The update contract remains as recorded in step 6 (ownership, permitted target URL/expiry changes and validation). A separate detailed update interaction was not walked through in this session.

#### Interaction outcome matrix

| Mapping state / requester | Redirect | Click history | Soft delete |
|---|---|---|---|
| Missing | 404 | 404 | 404 |
| Active, owner | Redirect; async click | Count + page | Success |
| Active, non-owner | Redirect; async click | 404 | 404 |
| Expired, owner | ExpiredLink | Count + page | Success |
| Soft-deleted, owner | 404 | Count + page | Success (idempotent) |

**Outcome:** Step 7 is complete for the agreed walkthrough scope. Step 8 will examine concurrency, edge cases, asynchronous failure handling and reliability.

### 8. Edge Cases, Trade-offs, Concurrency, and Future Enhancements — Completed

#### A. Atomic short-code creation

Two requests may both observe an available alias. A separate availability check followed by insertion is not sufficient. The repository must atomically claim the short code in the shared generated/custom namespace.

Database implementation: enforce UNIQUE(short_code), including soft-deleted mappings while retained. Attempt an insert and translate a short-code unique-constraint violation into DuplicateShortCodeException (not unrelated integrity errors). Custom aliases return a conflict; generated codes retry with a fresh ID, with a bounded retry policy. Do not reuse consumed IDs after failures.

```python
# Illustrative database repository pseudocode
def create(self, mapping):
    try:
        with db.transaction():
            db.insert(mapping)
    except ShortCodeUniqueConstraintViolation:
        raise DuplicateShortCodeException()
    return mapping
```

In-memory alternative (threads sharing one repository instance):

```python
from threading import Lock

class InMemoryURLMappingRepository:
    def __init__(self):
        self.mappings = {}
        self.lock = Lock()

    def create(self, mapping):
        with self.lock:
            if mapping.short_code in self.mappings:
                raise DuplicateShortCodeException()
            self.mappings[mapping.short_code] = mapping
        return mapping
```

A mutex (mutual exclusion) protects the critical section: check and insert cannot interleave with another cooperating writer. The context manager releases the lock even on exceptions. All competing mutations must use the same lock. A Python lock does not coordinate separate processes or servers.

#### B. CounterRepository: atomic unique integer allocation

Current interview emphasis: database-backed implementation of the existing `get_next_id() -> int` interface. ShortCodeGenerator remains independent of the storage mechanism.

```python
# DatabaseCounterRepository — illustrative pseudocode
def get_next_id(self):
    with db.transaction():
        row = db.select_counter_for_update()  # SELECT ... FOR UPDATE
        value = row.next_id
        db.update_counter(value + 1)
    return value  # only after successful commit
```

The row lock is held until commit or rollback. Concurrent transactions serialize the read and update. An atomic database sequence is another possible implementation.

Scaling option: reserve disjoint ranges of 1,000 or 10,000 IDs by advancing the database counter by the batch size in the same locked transaction. For example, reserve [0, 10000), then [10000, 20000). Each process consumes its own range locally. A local mutex protects the next-ID read, increment and range-exhaustion/refill coordination. Static/class variables alone are not thread-safe or shared across processes. Unused IDs after crashes or failed mapping saves are acceptable gaps; never reclaim them.

In-memory alternative for machine coding:

```python
from threading import Lock

class InMemoryCounterRepository:
    def __init__(self):
        self.next_id = 0
        self.lock = Lock()

    def get_next_id(self):
        with self.lock:
            value = self.next_id
            self.next_id += 1
            return value
```

Keep the critical section small; do not hold the counter lock while encoding or persisting mappings. If using a local range refill, serialize refill with consumption; avoid inconsistent nested lock ordering. Database locks coordinate range allocation across processes; local mutexes coordinate threads sharing state. Lead with the database implementation in this LLD and mention the mutex alternative briefly.

#### C. Resolution, updates and deletion

- Missing or soft-deleted mappings return 404; expired mappings are rejected (exact expired HTTP status remains unspecified). Invalid URLs, aliases and expiry values are validated.
- An in-flight redirect that already read a valid mapping may finish even if the owner concurrently updates or deletes it. Prioritize read availability and latency; accept a brief stale-read window. If caching is introduced, bound staleness through invalidation/TTL.
- Owner authorization remains mandatory. Concurrent authorized edits use last-write-wins (last committed update); optimistic version checks are unnecessary for the agreed scope. Update only permitted fields and avoid accidentally resurrecting deleted mappings.
- Repeated soft deletion is idempotent; historical analytics remain available to the owner. Alias reuse after expiry/deletion was not finalized; retained mappings remain subject to uniqueness.

#### D. Analytics trade-offs

Click events are written asynchronously to a separate analytics store; reports are eventually consistent. Successful redirects must not fail because analytics submission or persistence fails. Store individual events rather than a naive shared read-increment-write counter. If write throughput becomes a bottleneck, Celery workers and buffered batch inserts are a future optimization, not additional required classes today. Exact retry, deduplication and delivery guarantees remain unspecified; retries can duplicate events unless an idempotency mechanism is introduced.

#### E. Predictable sequential codes

Accepted current trade-off: sequential counter IDs plus Base62 are simple, compact and unique among generated IDs, but predictable. Range allocation does not eliminate enumeration risk. Short URLs are not access-control secrets.

Future improvement: apply a vetted format-preserving encryption scheme (AES-based FF1) to the unique integer before Base62 conversion, using a fixed secret key, fixed domain and consistent tweak. The permutation is one-to-one within its domain. For example, with a six-decimal-digit domain, 000010 and 000011 might map to 583721 and 294816 respectively (illustrative, not computed ciphertexts). Then Base62-encode the transformed integers. Select a sufficiently large domain for expected capacity and security; key/domain changes require collision-aware migration. This does not eliminate random guessing or collisions with custom aliases. Retain the unique constraint. Multiplication by a secret constant preserves uniqueness but exposes an arithmetic pattern and can increase code length.

**Outcome:** Step 8 complete for the agreed interview scope. The repository implementations above illustrate the concurrency contracts; the following enhancement is optional future work.

#### F. Future enhancement: multiple short-code generation algorithms

- Current design: retain the counter-based Base62 generator.
- Future design: support `ShortCodeGeneratorBase62` and `ShortCodeGeneratorHash` behind a common generator interface.
- If per-request algorithm selection becomes a requirement, accept a generation type and select the appropriate implementation. Custom aliases continue to bypass generation.
- Preserve the shared short-code uniqueness constraint. Hash-based generation needs an explicit collision/retry policy; its inputs and exact algorithm are not finalized.
- See step 9 for the proposed Strategy and Simple Factory design. The user subsequently elected to include this enhancement in machine coding (step 10).

### 9. Apply design principles and patterns — Completed

#### A. Design principles discussed

- **Single Responsibility Principle (SRP):** Controllers handle HTTP concerns, services coordinate business operations, repositories handle persistence, and Base62Converter handles encoding. ShortCodeGenerator coordinates ID allocation and encoding.
- **Separation of Concerns:** Maintain the router → controller → service → repository structure. Keep request handling, business logic, storage and utility logic separate.
- **Dependency Inversion Principle (DIP):** Services depend on repository abstractions rather than storage-specific implementations. ShortCodeGenerator depends on CounterRepository, allowing in-memory and database implementations. Depending on an abstraction and injecting a dependency are distinct concepts.

#### B. Repository Pattern — Current design

Encapsulate persistence behind URLMappingRepository, ClickEventRepository and CounterRepository contracts. Business logic remains independent of storage details. Concrete repositories implement the relevant contracts, including atomic uniqueness and ID allocation where required.

#### C. Future improvement — Strategy + Simple Factory

**Strategy Pattern (behavioral):** Encapsulates interchangeable algorithms behind a common contract. Introduce an abstract `ShortCodeGenerator` with `create_short_code(...)`; concrete `ShortCodeGeneratorBase62` and `ShortCodeGeneratorHash` override it. The service invokes the common method rather than implementing either algorithm. The final common method signature must accommodate the inputs required by both algorithms.

**Simple Factory (creational idiom):** Centralizes concrete object creation in a factory method. `ShortCodeGeneratorFactory.get_generator(generation_type)` creates or returns the corresponding generator. This is a simple factory, not necessarily the GoF Factory Method pattern.

```text
Router → URLMappingController → URLMappingService
                                      |
                                      +→ ShortCodeGeneratorFactory
                                      |       |
                                      |       +→ ShortCodeGeneratorBase62
                                      |       +→ ShortCodeGeneratorHash
                                      |
                                      +→ generator.create_short_code(...)
                                      +→ URLMappingRepository
```

Illustrative service flow (future only):

```python
generator = ShortCodeGeneratorFactory.get_generator(generation_type)
short_code = generator.create_short_code(...)  # common contract to be finalized
```

- Controller forwards the requested generation type; service calls the factory; factory selects the concrete generator; service invokes its common method and persists the mapping.
- The factory may create generators on demand or return reusable instances when safe. It must preserve shared counter state; it must not reset an in-memory counter for every request.
- Reject unsupported generation types. Do not mutate a shared service's generator field per request.
- No mandatory dependency injection, global initialization module or application-wide restructuring is needed for this approach. Constructor injection remains an optional alternative for a fixed strategy.
- **Open/Closed Principle (future application):** New generator implementations can be introduced without changing the service's generation logic; a simple factory's selection mapping may still need updating.

**Outcome:** Step 9 completed for the discussed scope. The Base62 design remains the baseline; the user subsequently elected to include Strategy and Simple Factory in machine coding (step 10).

### 10. Machine coding / implementation — Pending

#### A. Detailed folder structure

```text
url-shortener/
│
├── app/
│   ├── __init__.py
│   ├── main.py
│   ├── models/
│   │   ├── __init__.py
│   │   ├── url_mapping.py
│   │   └── click_event.py
│   ├── routers/
│   │   ├── __init__.py
│   │   ├── url_mapping_router.py
│   │   └── analytics_router.py
│   ├── controllers/
│   │   ├── __init__.py
│   │   ├── url_mapping_controller.py
│   │   └── analytics_controller.py
│   ├── services/
│   │   ├── __init__.py
│   │   ├── url_mapping_service.py
│   │   └── click_event_service.py
│   ├── repositories/
│   │   ├── __init__.py
│   │   ├── interfaces/
│   │   │   ├── __init__.py
│   │   │   ├── url_mapping_repository.py
│   │   │   ├── click_event_repository.py
│   │   │   └── counter_repository.py
│   │   └── in_memory/
│   │       ├── __init__.py
│   │       ├── url_mapping_repository.py
│   │       ├── click_event_repository.py
│   │       └── counter_repository.py
│   ├── utils/
│   │   ├── __init__.py
│   │   ├── base62_converter.py
│   │   └── short_code_generators/
│   │       ├── __init__.py
│   │       ├── short_code_generator.py
│   │       ├── base62_generator.py
│   │       ├── hash_generator.py
│   │       └── generator_factory.py
│   └── exceptions/
│       ├── __init__.py
│       └── exceptions.py
├── tests/
│   ├── __init__.py
│   ├── test_url_mapping_service.py
│   ├── test_click_event_service.py
│   ├── test_repositories.py
│   ├── test_short_code_generators.py
│   └── test_concurrency.py
├── requirements.txt
├── .gitignore
└── README.md
```

#### B. Custom exception types

- `URLNotFoundException`
- `InvalidURLException`
- `InvalidExpiryException`
- `ExpiredLinkException`
- `DuplicateShortCodeException`
- `InvalidAliasException`
- `UnauthorizedAccessException`
- `UnsupportedGeneratorException`
- `ShortCodeGenerationException`
- `RepositoryException`

#### C. Python code implementation — Pending

The user will independently implement the Python code and tests, including the Strategy and Simple Factory patterns discussed in step 9. The working LLD will subsequently be extended with the HLD components. No implementation code is supplied here.

## Interview progress

- [x] 1. Understand the problem
- [x] 2. Requirement gathering
- [x] 3. Identify entities and domain models
- [x] 4. Define class responsibilities
- [x] 5. Design relationships and interfaces
- [x] 6. Define API and method signatures (within agreed one-hour scope)
- [x] 7. Design object interactions (agreed walkthrough scope)
- [x] 8. Edge Cases, Trade-offs, Concurrency, and Future Enhancements
- [x] 9. Apply design principles and patterns
- [ ] 10. Machine coding / implementation

**Next session:** Step 10 — Machine coding / implementation.

**Record convention:** This captures the recoverable actual interview decisions, including the current voice corrections. Where an exact field name, return type or route string was not established in the available discussion, the conceptual contract is recorded rather than inventing a final implementation.
