# Url Shortner

## HLD
<img width="2271" height="1363" alt="image" src="https://github.com/user-attachments/assets/9370af5c-7beb-4f64-aa8c-aa366b726151" />



# System Design: URL Shortener

## 1. Requirements
Build a service that takes a long URL and generates a compact, unique short URL. When a user visits the short URL, the service redirects them to the original destination while capturing click analytics asynchronously without slowing down the redirect.

---

## 2. Back-of-the-Envelope Estimation

### SQL vs. NoSQL Selection
* **Choice:** Relational database (SQL) over NoSQL.
* **Reasoning:** The data has clear relational relationships—specifically between **URL and User** and between **URL and Analytics** data—making a relational structure a natural fit.

### Traffic
* **Writes:** 10M new URLs/month
* **Reads:** 100x read-to-write ratio = 1B reads/month

### Database Storage
* **Row Size Assumption:** 500 bytes per database row.
* **Monthly Storage:** $10\text{M rows} \times 500\text{ bytes} = 5\text{ GB/month}$.
* **Yearly Storage:** $5\text{ GB/month} \times 12 = 60\text{ GB/year}$.
* **5-Year Horizon:** $60\text{ GB/year} \times 5 = 300\text{ GB}$ over 5 years.
* **Decision:** 300 GB fits comfortably within a single database instance without needing upfront sharding.

### Cache (Redis) Storage
* **Caching Strategy:** Store 20% of a year's requests in Redis for faster access.
* **Cached Payload:** Only the short URL and long URL are stored in Redis (not the complete 500-byte database row), assumed at **200 bytes** per entry.
* **Redis Sizing:** ~5 GB of Redis memory based on caching 20% of the yearly volume at 200 bytes per record.

---

## 3. Functional Requirements
1. **Shorten URL:** Accept a long URL and return a unique short URL.
2. **Redirect:** Redirect users visiting the short URL to the original long URL.
3. **Click Analytics:** Track click counts and request metadata (referrer, user details, timestamp) for each redirect.

---

## 4. Non-Functional Requirements
1. **Low Latency:** Round-trip response time must stay under **100 ms**.
2. **Availability Over Consistency:** The system should prioritize availability over consistency—even when updates are rare, whenever an update happens, staying available takes priority over strict consistency.
3. **High Throughput & Scalability:** Must support high read traffic and handle analytics writes in batches without creating bottlenecks on the database or message broker.
4. **Eventual Consistency for Analytics:** Click analytics are updated asynchronously in batches rather than synchronously on every redirect, so analytics can be eventually consistent.

---

## 5. Core Entities
1. **User:** Represents the user creating and managing shortened URLs.
2. **URL Mapping:** Represents the mapping between the generated short code (`short_url`), the original `long_url`, ownership (`user_id`), and aggregated click metrics.
3. **Analytics Mapping:** Represents granular click event records tied to a shortened URL (user details, referrer, timestamp).

---

## 6. APIs & System Interface

### 6.1 API Endpoints

#### User API
* `POST /api/v1/user`
  * **Purpose:** Create a new user.
  * **Input:** User registration details.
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
  * **Purpose:** Delete an existing short URL mapping.
  * **Output:** Deletion confirmation

#### Redirection API
* `GET /{short_code}`
  * **Purpose:** Redirect to the original `long_url` (HTTP `302`) and asynchronously log click analytics.

### 6.2 Database & System Storage Interface
* **`users` table:** Stores user accounts (`id`, user details, timestamps).
* **`urls` table:** Stores the mapping between `short_url` (`short_code`) and `long_url`, `user_id`, and aggregated `click_count`. The `short_url` (`short_code`) column is **unique** and **indexed**.
* **`click_analytics` table:** Stores granular click event records (`short_code`, user details, referrer, timestamp).
* **Range tracking table:** Maintains a single row holding the range state (current active range / next active range / final range) so servers can lease ID blocks via an atomic transaction.

---

## 7. Data Flow

### 7.1 Write Flow (URL Creation)
1. Client sends a `long_url` to `POST /api/v1/url`.
2. Application server allocates IDs from its in-memory range of 1,000 numbers (fetched from the range-tracking database row inside an atomic transaction that increments the range by 1,000 when a new block is needed), converts the ID into a **Base62** string (`short_url` / `short_code`), and saves the mapping in the database.
3. Redis is **not** updated during the write flow; the service returns the `short_url` directly to the client.

### 7.2 Read & Analytics Flow (Redirection)
1. Client requests `GET /{short_code}`.
2. Service checks Redis first.
   * If found in Redis, it proceeds directly with the cached `long_url`.
   * If not in Redis, it fetches the record from the database (if it exists), **updates Redis first**, and then returns the response to the user.
3. Service pushes the click event details into a **Redis List** (`RPUSH`) as a non-blocking operation and immediately returns the redirect response.
4. Periodically, **Celery Beat** triggers a **Celery Worker** to pop accumulated click events from the Redis list and execute a single bulk `UPSERT`/insert into the database.

---

## 8. High-Level Design (HLD) & Core Mechanics

### 8.1 Range-Based ID Allocation & Decimal-to-Base62 Logic
* **Range Calculation from Database Row:** A dedicated database table holds a single row tracking the range state (current active range / next active range / final range). Whenever an active server needs a new batch, it runs an atomic transaction on that row, reads the range, increments it by **1,000**, and stores that block of 1,000 in its own server memory. While running, each active server serves the next 1,000 requests from local memory without repeatedly checking range availability.
* **Decimal-to-Base62 Encoding:** Each allocated base-10 integer ID is converted into Base62 (`[0-9, a-z, A-Z]`). Because decimal-to-Base62 conversion is a 1-to-1 mapping, every unique decimal ID produces a unique short code without collision checks.

### 8.2 Caching Layer (Redis)
* Redis (~5 GB provisioned) sits in front of the database to absorb the 100x read load, storing only the `short_url -> long_url` mapping (~200 bytes per entry) for the top 20% of yearly traffic so redirects stay well under 100 ms.
* Redis is **not** updated on writes; on a read cache miss, if the request exists in the database, Redis is updated first before returning to the user.

### 8.3 Database Replication Setup
* The database setup uses **one write replica** and **two read replicas** to handle write durability/failover and serve read traffic.

---

## 9. Deep Dives & Scaling Bottlenecks

### 9.1 Additional Problems Identified
* **Cache Stampedes on Viral URLs:** High traffic on popular/viral URLs can trigger a cache stampede if entries miss or expire simultaneously; using distributed locking ensures only one process queries the database while others wait.
* **Database Connection Pool Exhaustion & Row Contention:** Row-by-row database updates and individual per-event persistence can exhaust database connection pools and cause row-level contention, which is mitigated by using atomic bulk updates instead of row-by-row writes.

### 9.2 Click Analytics Write Bottleneck
* **The Problem:**
  * Writing click counts and granular request metadata (user details, referrer) directly to the database on every redirect creates a severe write bottleneck.
  * Dispatching one individual Celery task per click into RabbitMQ (the Celery queue) at high scale floods the broker and forces Celery workers to pick up tasks one by one and execute individual database writes.

### 9.3 Potential Solutions & Celery Batching Architecture

#### Solution 1: Redis List Buffer + Celery Beat & Bulk DB Update (Recommended)
1. **Queue in Redis List:** Instead of creating separate Redis keys per click or firing individual Celery tasks per redirect, push each click event payload into a **single Redis List** (acting as a queue).
2. **Celery Beat Scheduler:** Configure **Celery Beat** (acting as a cron scheduler, not a worker) to fire a scheduled task every 5–10 minutes.
3. **Bulk Processing via Celery Worker:** When triggered, the **Celery Worker** pops all accumulated click events from the Redis list, groups/aggregates them in memory, and performs **one combined bulk update/insert** into the database in a single request.
4. **Why this works:** Avoids flooding RabbitMQ with millions of individual tasks, avoids writing a custom worker/retry loop from scratch by reusing Celery, and replaces individual DB hits with a single bulk transaction.

#### Solution 2: RabbitMQ + Celery Canvas `group`
* Celery provides a workflow syntax called a **Canvas `group`**, which bundles multiple task signatures to run concurrently and attaches a single **callback** task once all tasks in the group complete.
* While workers still pick up individual tasks, the coordinator tracks the group and fires the callback at the end to execute a single bulk `UPSERT` in the database.
