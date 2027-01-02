# Kubernetes Core Concepts — Notes

## Cluster Overview: Control Plane + Worker Nodes
Before the details, here's the whole cluster at a glance — two halves
that split the work: the **control plane** decides and records what
*should* be running, the **worker nodes** actually run it.

```
+-------------------------------------------------------------+
|            CONTROL PLANE  (managed by AWS on EKS)           |
+-------------------------------------------------------------+
| +------------+  +------+  +-----------+  +----------------+ |
| | API Server |  | etcd |  | Scheduler |  | Controller Mgr | |
| +------------+  +------+  +-----------+  +----------------+ |
+-------------------------------------------------------------+

        |  kubelet registers + sends heartbeat / pod status
        |  scheduler assigns pods to this worker
        v

+----------------------------------------------+
| WORKER NODE  (EC2 instance, in a Node Group) |
+----------------------------------------------+
| +---------+  +------------+  +------------+  |
| | kubelet |  | kube-proxy |  | Pods (x N) |  |
| +---------+  +------------+  +------------+  |
+----------------------------------------------+
```

- **Control plane** (you never run this yourself on EKS — AWS manages
  it): the **API server** is the only door in or out; **etcd** is the
  single source of truth (every object — Deployment, ReplicaSet, Pod,
  Service, Node — is a record here); the **scheduler** assigns a worker
  to any pod that doesn't have one yet; the **controller manager**
  hosts all the individual controllers (Deployment, ReplicaSet, Node
  Lifecycle, EndpointSlice, HPA, and more) — each one narrowly scoped
  to its own object type.
- **Worker node** (an EC2 instance, one per machine, many per cluster):
  **kubelet** registers the machine, starts/restarts/health-checks
  containers, and reports status back to the API server; **kube-proxy**
  writes the local network rules that route Service traffic to real
  pod IPs; the **Pods** are where your actual containers run.
- The two halves only ever talk through the **API server** — a worker's
  kubelet never talks to another worker, and the scheduler never talks
  to a kubelet directly either; everything is written to etcd via the
  API server and picked up from there.
- There are normally **multiple worker nodes** (a Node Group) and
  **multiple copies of each control-plane component** for redundancy —
  this diagram shows one of each to keep it simple.

---

## End-to-End Flow: A Real Sequence Diagram Per Scenario
- **If you're reading this for the first time, or revising the
  concept from scratch, read the whole document first, and come to
  this section last.**
- **The one rule behind every diagram below:** every watcher —
  Scheduler, every controller, kubelet, kube-proxy, the Gateway, and
  kube-dns — first pulls the full list from the API Server once at
  startup, then only ever gets pushed each later change after that.
- To see the diagrams in full screen, and with interactive colors,
  you can visit [mermaid.live](https://mermaid.live).

### 1. Fresh deploy + becoming ready for traffic

**1a — getting the pod scheduled:**
```mermaid
sequenceDiagram
    participant User
    participant API as API Server
    participant etcd
    participant DC as Deployment Ctrl
    participant RSC as ReplicaSet Ctrl
    participant Sched as Scheduler

    User->>API: kubectl apply (Deployment YAML)
    API->>etcd: write Deployment record
    etcd-->>API: write acknowledged
    API-->>DC: push: new Deployment (DC is watching)
    DC->>API: create ReplicaSet record
    API->>etcd: write ReplicaSet record
    etcd-->>API: write acknowledged
    API-->>RSC: push: new ReplicaSet (RSC is watching)
    RSC->>API: create N Pod records (node: empty)
    API->>etcd: write Pod records
    etcd-->>API: write acknowledged
    API-->>Sched: push: unscheduled Pod (Sched is watching)
    Sched->>API: read Node records
    API->>etcd: read Node records
    etcd-->>API: Node records
    API-->>Sched: Node records
    Sched->>API: assign worker, write node name
    API->>etcd: update Pod record (node name)
    etcd-->>API: write acknowledged
```

**1b — starting it and going live (continues right after 1a):**
```mermaid
sequenceDiagram
    participant API as API Server
    participant etcd
    participant Kubelet
    participant Reg as Image Registry (e.g. ECR)
    participant EPS as EndpointSlice Ctrl

    API-->>Kubelet: push: Pod assigned to this worker (Kubelet is watching)
    Kubelet->>Reg: pull image (straight from the registry, not via API Server)
    Reg-->>Kubelet: image
    Note over Kubelet: starts containers locally
    Kubelet->>API: readiness probe passes, Pod = Ready
    API->>etcd: update Pod record (Ready)
    etcd-->>API: write acknowledged
    API-->>EPS: push: Pod is Ready (EPS is watching)
    EPS->>API: write ready Pod IP list for the Service
    API->>etcd: write EndpointSlice record
    etcd-->>API: write acknowledged
```
Every box only ever talks to **API Server** — never to each other
directly — and **API Server** is the only box that ever touches
**etcd**, with the write always acknowledged back before anything
downstream is notified. Every "push" step is that controller's own
long-lived watch connection firing; every other step is a direct call.

### 2. An external request arrives
```mermaid
sequenceDiagram
    participant Client
    participant LB as AWS Load Balancer
    participant GW as Gateway Pod
    participant Pod as App Pod

    Note over GW: already holds, in memory:<br/>HTTPRoute (path rules) +<br/>EndpointSlice (ready pod IPs)
    Client->>LB: HTTPS request
    LB->>GW: forwards request
    GW->>Pod: routes to a ready Pod
    Pod-->>GW: response
    GW-->>LB: response
    LB-->>Client: response
```

### 3. One pod calls another by name (e.g. app → RabbitMQ)
```mermaid
sequenceDiagram
    participant App as App Pod
    participant DNS as kube-dns
    participant KP as kube-proxy (same worker)
    participant RMQ as RabbitMQ Pod

    App->>DNS: resolve "rabbitmq" service name
    DNS-->>App: Service's virtual IP (from in-memory table)
    App->>KP: send request to virtual IP
    Note over KP: local rule rewrites it to<br/>a real, ready Pod IP
    KP->>RMQ: forwards request
    RMQ-->>App: response
```

### 4. Traffic spike — pod autoscaler (HPA) scales out
```mermaid
sequenceDiagram
    participant MS as Metrics Server
    participant HPA as HPA Controller
    participant API as API Server
    participant etcd
    participant RSC as ReplicaSet Ctrl
    participant Sched as Scheduler
    participant Kubelet

    MS->>HPA: CPU percent per pod
    HPA->>API: raise Deployment's replica count
    API->>etcd: update Deployment record (replicas)
    etcd-->>API: write acknowledged
    API-->>RSC: push: new desired count (RSC is watching)
    RSC->>API: create more Pod records
    API->>etcd: write new Pod records
    etcd-->>API: write acknowledged
    API-->>Sched: push: unscheduled Pod (Sched is watching)
    Sched->>API: read Node records
    API->>etcd: read Node records
    etcd-->>API: Node records
    API-->>Sched: Node records
    Sched->>API: assign worker
    API->>etcd: update Pod record (node name)
    etcd-->>API: write acknowledged
    API-->>Kubelet: push: Pod assigned to this worker
    Kubelet->>API: pull image, start containers, Ready
    API->>etcd: update Pod record (Ready)
    etcd-->>API: write acknowledged
```
From the **ReplicaSet Ctrl** step onward this is the exact same chain
as Diagram 1a/1b — the HPA only ever changes one number on the
Deployment; everything after that is identical to a fresh deploy.

### 5. Workers are full — node autoscaler adds a machine
```mermaid
sequenceDiagram
    participant Sched as Scheduler
    participant API as API Server
    participant etcd
    participant CAS as Cluster Autoscaler
    participant AWS
    participant NewKubelet as New Worker's kubelet

    Sched->>API: no room - mark Pod Pending/Unschedulable
    API->>etcd: write Pod record (Pending)
    etcd-->>API: write acknowledged
    API-->>CAS: push: Pending Pod (CAS is watching)
    CAS->>AWS: add one more worker to the Node Group
    AWS->>NewKubelet: boots new EC2 machine
    NewKubelet->>API: registers as a new Node
    API->>etcd: write Node record
    etcd-->>API: write acknowledged
    API-->>Sched: push: new Node available (Sched is watching)
    Sched->>API: assigns the waiting Pod to the new Node
    API->>etcd: update Pod record (node name)
    etcd-->>API: write acknowledged
```
**Scheduler** and **Cluster Autoscaler** never talk to each other —
the Pending Pod record, sitting in etcd, is the only thing that
connects them. Every write now shows the round trip: the writer only
ever hands data to the **API Server**, which writes to **etcd** and
gets an acknowledgment back, before anything downstream is notified.

### 6. A single container crashes (pod itself is fine)
```mermaid
sequenceDiagram
    participant C as Container
    participant Kubelet

    C--xKubelet: crashes (OOMKilled, or app exception)
    Note over Kubelet: restarts the SAME container<br/>inside the SAME pod —<br/>no API Server round-trip,<br/>no ReplicaSet/Scheduler involved at all
    Kubelet->>C: starts it again
```

### 7. A whole worker machine dies
```mermaid
sequenceDiagram
    participant Kubelet as Dead Worker's kubelet
    participant API as API Server
    participant etcd
    participant NLC as Node Lifecycle Ctrl
    participant RSC as ReplicaSet Ctrl
    participant Sched as Scheduler

    Kubelet--xAPI: heartbeat stops arriving
    NLC->>API: read Node records (stale heartbeat check)
    API->>etcd: read Node records
    etcd-->>API: Node records
    API-->>NLC: Node records
    NLC->>API: marks Node NotReady plus taints it
    API->>etcd: update Node record (NotReady, taint)
    etcd-->>API: write acknowledged
    Note over NLC: waits a grace period (about 5 min)
    NLC->>API: evicts (deletes) that worker's Pod records
    API->>etcd: delete those Pod records
    etcd-->>API: delete acknowledged
    API-->>RSC: push: count dropped below desired (RSC is watching)
    RSC->>API: create replacement Pod records
    API->>etcd: write new Pod records
    etcd-->>API: write acknowledged
    Note over RSC,Sched: same chain as a fresh deploy, on a different worker, from here
```
The dashed arrow is an *absence* — kubelet stops sending, it doesn't
send a message. Node Lifecycle Ctrl only notices because it's
watching the Node record's last-heartbeat timestamp go stale. From
**ReplicaSet Ctrl** onward, same chain as Diagram 1 again.

**One line per scenario, for quick recall:**
- **Fresh deploy:** Deployment → ReplicaSet → Pod (no node) →
  Scheduler assigns → kubelet starts it → Ready → EndpointSlice updates.
- **External request:** Load Balancer → Gateway (already knows the
  routes + ready pods) → app Pod.
- **Pod-to-pod:** CoreDNS gives the Service's virtual IP → local
  kube-proxy rule rewrites it to a real pod IP.
- **CPU-based scale-out:** HPA raises the replica count → same chain
  as a fresh deploy repeats.
- **Workers full:** Pod stuck Pending → Cluster Autoscaler adds a
  worker → Scheduler retries.
- **One container crashes:** 100% local to kubelet — nothing else in
  the cluster even notices.
- **A whole worker dies:** Node Lifecycle Controller evicts its pods
  once heartbeats stop and the grace period passes → same fresh-deploy
  chain recreates them elsewhere.

---

## The Core Idea: Desired State
Kubernetes doesn't take one-time orders — you declare a *desired state*
(e.g. "3 copies of this app running"), and a control loop continuously
compares that to reality and fixes any gap. This loop never stops.

---

## Pods

```
┌───────────────────────────────┐
│              POD              │
│ ┌───────────────┐ ┌─────────┐ │
│ │ app container │ │ sidecar │ │
│ └───────────────┘ └─────────┘ │
└───────────────────────────────┘
private IP, ephemeral - runs on a Worker Node
containers share localhost + storage
```

- Smallest deployable unit in Kubernetes. Runs on worker nodes, not the
  control plane.
- Usually one container per pod, but can hold more than one
  (**sidecar pattern** — e.g. a DB proxy container running alongside the
  app container in the same pod, sharing localhost and storage).
- Each pod carries a **label** (e.g. `app: url-shortener`). All pods of
  the same logical group share the same label; only their names differ.
- CPU and memory limits are set **per container**, not per pod.
  - Exceed CPU limit → throttled, runs slower (no crash).
  - Exceed memory limit → **OOMKilled** by the node's Linux kernel OOM
    killer — the container is killed and kubelet restarts it *inside
    the same pod*. The pod itself survives.
- Pods are ephemeral — they get a new private IP every time they're
  replaced. Nothing ever talks to a pod directly by IP.
- Local pod storage is temporary and vanishes when the pod dies; data
  that must survive lives in a separate volume or an external database.

---

## Deployments & ReplicaSets

```
┌──────────────────┐         ┌────────────┐         ┌─────────┐
│ Deployment       │ -owns-> │ ReplicaSet │ -owns-> │ Pod  x3 │
│ image, replicas, │         │ desired: 3 │         └─────────┘
│ pod template     │         └────────────┘
└──────────────────┘
```
- Deployment → rollout/rollback happens **between ReplicaSets**
- ReplicaSet → create/delete **pod records** to match desired count

- A **Deployment** is a Kubernetes object (a file you write and `kubectl
  apply`), not a wrapper that "runs" anything itself. It declares desired
  state: which container image, how many replicas, a selector label, and
  a pod template.
- A Deployment doesn't manage pods directly — it creates and owns a
  **ReplicaSet**. The ReplicaSet is the actual counter: it watches how
  many pods exist vs. how many are wanted, and creates/deletes pod
  *records* to close the gap.
  Chain: **Deployment → ReplicaSet → Pods**.
- Each Deployment file has three main parts:
  1. **replicas** — the desired pod count (e.g. 3).
  2. **selector** — the label used to find *its own* pods (for counting).
     Note: this is a *different* selector from the one on a Service. Both
     use the same label, but for different purposes — Service selector is
     for **routing traffic**, Deployment selector is for **counting/ownership**.
  3. **pod template** — the blueprint for every pod it creates: container
     image, CPU/memory limits, probes, labels, env vars.
- **Why the ReplicaSet layer exists:** it's what makes rolling updates
  possible. Each app version gets its own ReplicaSet. Shipping v2 creates
  a new ReplicaSet; the Deployment gradually shifts pod count from the
  old ReplicaSet to the new one — starting new (v2) pods, waiting for
  them to pass their readiness check, only then removing old (v1) pods.
  This is how you never dip below the desired count and get zero-downtime
  updates. A broken rollout can be rolled back with one command.
- A cluster holds **many Deployments**, not one — typically one per
  independently-scaled piece of the system (e.g. API, Celery workers).
  Stateful pieces like Redis/RabbitMQ/MySQL often use a different object
  (StatefulSet) or, on AWS, are run outside the cluster entirely as
  managed services (ElastiCache, Amazon MQ, RDS).

**Division of responsibility:**

| Component | Manages | Never touches |
|---|---|---|
| Deployment controller | ReplicaSets (versions, rollout/rollback) | Pods |
| ReplicaSet controller | Pod *records* (create/delete to match count) | Containers |
| Scheduler | Assigning a node to each unscheduled pod record | Running containers |
| kubelet (on node) | Starting/restarting actual containers, health probes, status reporting | etcd directly |

---

## Services

```
                traffic
                   |
                   v
┌─────────────────────────────────────────┐
│ Service                                 │
│ (stable address; selector e.g. app=api) │
└─────────────────────────────────────────┘
                   |  routing rules written by kube-proxy
                   v  (on every worker node)
┌─────┐   ┌─────┐   ┌─────┐
│ Pod │   │ Pod │   │ Pod │
└─────┘   └─────┘   └─────┘
(all pods matching the Service's selector label)
```

- Pods' IPs change constantly, so something needs to provide one stable
  address in front of a group of pods — that's a **Service**.
- A Service has a **selector** — the label it looks for. Any pod carrying
  that label receives its traffic. The Service record itself holds no
  pod IPs — it's just config: a name, a selector label, and a port.
- A Service is *not* a running program — it's a saved rule/object.
  **kube-proxy**, a small daemon running on every worker node, watches
  Services and the live list of ready pods, and writes the actual
  network routing rules that make the Service's address work.
- Each independent piece gets its own Service (API, Redis, RabbitMQ,
  notification service, etc.). Internal services (Redis, RabbitMQ)
  should never be exposed publicly — only reachable from inside the
  cluster, by other pods calling them by Service name.
- Default traffic spreading across pods behind a Service is effectively
  random, not a managed round-robin by default (though some proxy modes
  can do true round-robin).

---

## Namespaces
- A namespace is like a folder inside one cluster — used to separate
  environments (dev/staging/prod) or teams within a single cluster.
- Object names only need to be unique within their own namespace.

---

## Config & Secrets
- **ConfigMap** — plain, non-sensitive settings (env-var style config).
- **Secret** — for sensitive values like passwords. Important caveat: by
  default a Secret is only **base64-encoded, not encrypted** — anyone who
  can read it can decode it instantly.
- Kubernetes decodes secrets itself and hands the app the plain value as
  an environment variable; the app (e.g. Pydantic's `SecretStr`) then
  prevents it from leaking into logs/prints.
- Production practice: don't hand-type secrets with `kubectl`. Store the
  real value in **AWS Secrets Manager** or **Parameter Store** (as a
  `SecureString`), and use **External Secrets Operator** (running
  in-cluster, needs an IAM role on EKS) to sync it automatically into a
  Kubernetes Secret. Never commit a Secret manifest with real values to
  git.

---

## Getting Traffic In: Gateway (successor to Ingress)

```
 Internet ──► AWS Load Balancer ──► Gateway ──► Service ──► Pod
             (public IP,           (public door;   (picked      (by label
              port 443)             TLS/ACM here)   by path)      selector)

┌──────────────────────────────────────────────┐
│ Gateway holds the attached HTTPRoute's path  │
│ rules (/links -> API Service, /notify ->     │
│ notify Service).                             │
│                                              │
│ A request never goes to the HTTPRoute on its │
│ own - it hits the Gateway, which uses those  │
│ rules to pick the Service to forward to.     │
└──────────────────────────────────────────────┘

   Gateway + HTTPRoute = config only (no traffic moves by themselves)
   AWS Load Balancer Controller (pods on worker nodes) reads both and
   provisions/configures the real load balancer
```

- All pods and Services only have **private IPs** — nothing inside the
  cluster is reachable from the internet by default.
- **Ingress** was the original object for exposing services publicly —
  one object holding the public door, routing rules, and vendor-specific
  extras together. It's now API-frozen (still works, no new features),
  and the popular community NGINX Ingress controller was retired in 2026
  with no further fixes.
- **Gateway API** is the recommended replacement, splitting the job into
  two objects:
  - **Gateway** — the public door itself. Declares a public address and
    listens on a port (e.g. 443 for HTTPS). Holds the **TLS certificate**
    and terminates HTTPS here (**TLS termination**) — after this point,
    traffic inside the cluster is usually plain HTTP. On AWS, the
    certificate normally comes free from **AWS Certificate Manager (ACM)**,
    attached to the load balancer the controller provisions. On its own,
    the Gateway does no routing.
  - **HTTPRoute** — the routing rule sheet. A separate file that attaches
    to a named Gateway (via `parentRefs`) and maps paths to Services
    (e.g. `/links` → API Service, `/notify` → notification Service).
- Neither object moves traffic by itself — they're just config/YAML. A
  **controller** (an add-on program running as pods on your worker nodes,
  e.g. the AWS Load Balancer Controller on EKS) watches these objects and
  does the real work: provisions an actual AWS load balancer matching the
  Gateway, and configures its routing to match the HTTPRoute.
- **Full request flow:** a request never goes to the HTTPRoute directly
  — it hits the **Gateway's** public address. The Gateway (which holds
  the attached HTTPRoute's path-based rules) works out which Service the
  path belongs to, and forwards there. Service then picks a healthy Pod
  by label selector.
  Internet → AWS Load Balancer (public IP) → Gateway (using HTTPRoute
  data) → Service (by label selector) → healthy Pod.
- Only services meant to be public (API, notification service) get an
  HTTPRoute. Internal-only services (Redis, RabbitMQ) never get one.

---

## Health Probes (run by kubelet, not the Deployment)

```
 kubelet ──calls──► GET /health (liveness)   fail ──► restart container (same pod)
 kubelet ──calls──► GET /health (readiness)  fail ──► Service withholds traffic
                                              pass ──► pod added back to routing
```

- Probes exist because a container process can be "running" but the app
  inside can be stuck, overloaded, or still starting up — Kubernetes
  wouldn't otherwise know the difference. Probes are defined in the pod
  template and **executed by the kubelet** on the node, which calls your
  app's own health endpoint (e.g. FastAPI's `/health`) on a schedule.
- **Liveness probe** — asks "is the app alive?" On failure: kubelet
  **restarts the container** (pod stays).
- **Readiness probe** — asks "is the app ready for traffic?" On failure:
  **no restart** — the Service simply stops sending that pod traffic
  until it passes again. Used for slow startups (e.g. waiting on
  MySQL/Redis connections) and is also what rolling updates wait on
  before retiring an old pod.

---

## Container failure vs. Pod failure — the full distinction

```
 Container crash / OOM ──► handled LOCALLY by kubelet ──► restart in same pod
                                                           (no ReplicaSet involved)

 Whole Node goes down ──► kubelet heartbeat stops ──► control plane marks
                          pods down ──► ReplicaSet controller creates
                          replacement pod records ──► scheduler assigns
                          them to OTHER healthy nodes
```

- **Container-level failure** (e.g. OOM kill by the node's Linux kernel,
  liveness probe failure, app crash): handled entirely **locally by the
  kubelet** on that node. It restarts the container **inside the same
  pod**. No controller, scheduler, or ReplicaSet involvement. Repeated
  failures lead to backoff delays, seen as `CrashLoopBackOff`.
- **Pod-level failure** (the pod itself is lost — most commonly because
  the **entire node goes down**): the kubelet on that node goes silent
  (stops sending heartbeats). The control plane marks the node (and its
  pods) as down. The **ReplicaSet controller** notices the pod count has
  dropped below desired, and creates replacement pod records — which the
  scheduler then assigns to *other*, healthy nodes.
- The kubelet continuously reports **both** container-level status
  (running/crashed/ready, restart counts) *and* pod-level status, plus a
  regular **node heartbeat** to the control plane.

---

## The Control Plane, etcd, and Controllers

Every Kubernetes object — Deployment, ReplicaSet, Pod, Service, Node — is
just **data stored in etcd**, the control plane's small key-value
database (accessed only through the **API server**, the front door of
the control plane). Objects themselves don't "do" anything; separate
programs called **controllers** read that data and act on it. All the
built-in controllers run together inside one control-plane program
called the **controller manager**.

```
 kubectl apply
       |
       v
┌─────────────────────────────────────┐
│ API server                          │
│ (only component that talks to etcd; │
│ everyone else goes through it)      │
└─────────────────────────────────────┘
       |
       v
┌────────────────────────────────────┐
│ etcd                               │
│ (source of truth - every object is │
│ ONE record here)                   │
└────────────────────────────────────┘
       |
   +---+----+
   v        v
┌─────────────────────────┐    ┌────────────────────┐
│ Controller Manager      │    │ Scheduler          │
│ (Deployment controller, │    │ (assigns a node to │
│ ReplicaSet controller)  │    │ each pending pod)  │
└─────────────────────────┘    └────────────────────┘
                              |
                              v  (via API server)
┌───────────────────────────────────────┐
│ WORKER NODE                           │
│ kubelet - starts/restarts containers, │
│ runs probes, reports status           │
└───────────────────────────────────────┘
```

```
etcd - what's actually sitting inside it (a record per object, keyed
by kind + name; every one of these is read/written only via the API
server, never directly):

┌────────────────────────────────────────────────────────────────────┐
│ kind: Deployment   name: url-shortener-api       replicas: 3       │
│ kind: ReplicaSet   name: url-shortener-api-7f9d   desired: 3       │
│ kind: Pod          name: ...-7f9d-a1              node: ""         │
│ kind: Pod          name: ...-7f9d-b2              node: w1         │
│ kind: Pod          name: ...-7f9d-c3              node: w2         │
│ kind: Service      name: url-shortener-api       selector: app=api │
│ kind: Node         name: w1   cpu-free: 2.1       heartbeat: ok    │
└────────────────────────────────────────────────────────────────────┘

-> The Deployment controller reads/writes the Deployment + ReplicaSet
   records. The ReplicaSet controller reads/writes the Pod records.
   The Scheduler fills in each Pod's empty "node" field. None of them
   touch each other's records.
```

**The control plane has four main parts:**
1. **API server** — the only component that talks to etcd. Every other
   component (controllers, scheduler, every kubelet) reads and writes
   exclusively through it — never directly to etcd.
2. **etcd** — the single source of truth; every object is a record here.
3. **Scheduler** — assigns a node to each unscheduled pod record.
4. **Controller manager** — hosts all built-in controllers (Deployment
   controller, ReplicaSet controller, etc.), each with a narrow job.

### The full chain for a fresh Deployment (e.g. 1 pod, 2 containers)

```
 kubectl apply  ──►  [1] API server writes Deployment record to etcd
                              │
                              ▼
 [2] Deployment controller ──► creates ReplicaSet record (etcd)
                              │
                              ▼
 [3] ReplicaSet controller ──► writes N Pod records, node field empty
                              │
                              ▼
 [4] Scheduler ──► reads Node records, picks a healthy worker,
                    writes worker name into each Pod record
                              │
                              ▼
 [5] kubelet (on that worker) ──► sets up pod → pulls image (ECR) →
                                   starts containers → reports "running"
                              │
                              ▼
       readiness probe passes ──► pod marked Ready
```

1. You `kubectl apply` the Deployment YAML → the API server writes a
   **Deployment record** into etcd.
2. The **Deployment controller** reads that record and creates a new
   **ReplicaSet record** in etcd. Its job is scoped to ReplicaSets
   only — it never touches pods directly. During a rolling update, its
   job is shifting the `replicas` count between old and new ReplicaSets.
3. The **ReplicaSet controller** reads the ReplicaSet record (which just
   holds a desired count) and, seeing 0 pods exist, writes that many
   **Pod records** into etcd (via the API server) — each with an empty
   node-name field. No containers exist yet.
4. The **scheduler** watches (through the API server) for Pod records
   with no node assigned. For each one:
   - It reads the **Node records** (`kind: Node`) in etcd — one per
     worker, continuously updated by that worker's own kubelet with its
     free CPU/memory and a heartbeat.
   - It picks a healthy, suitably-resourced worker.
   - It writes that worker's name into the pod record, through the API
     server. The scheduler **never talks to a worker or kubelet
     directly** — everything goes through the API server.
5. **kubelet**, on the assigned worker, is never idle — it holds an
   open, long-running watch on the API server for pods carrying its own
   worker's name (pull-based, but near-instant). When it sees one, it
   takes over, in order:
   1. **Sets up the pod** — creates the pod's own network namespace and
      storage space. No containers running yet.
   2. **Pulls the image** — e.g. from AWS ECR, where you pushed it
      earlier.
   3. **Starts the containers** inside the pod, via the node's container
      runtime (e.g. containerd).
   4. **Reports status back** to the API server — pod is running.
   5. The **readiness probe** begins. Once it passes, the pod is marked
      ready.
- Both containers of a multi-container pod always land on the same
  worker together.

### From "ready" to receiving traffic

```
 kubelet marks pod Ready ──► EndpointSlice controller notices
                              │
                              ▼
        updates EndpointSlice record (list of ready pod IPs
        matching the Service's selector)
                              │
                              ▼
        kube-proxy (on every worker) reads it ──► writes real
        routing rules ──► traffic now reaches that pod
```

- The Service record itself holds no pod list — it's static config
  (name, selector, port).
- When kubelet marks a pod ready, a controller (the **EndpointSlice
  controller**) notices and updates a separate record — an
  **EndpointSlice** — listing the IPs of currently-ready pods matching
  that Service's selector.
- **kube-proxy** on each worker reads the EndpointSlice (via the API
  server) and writes the real routing rules, so traffic to the Service's
  address actually reaches a ready pod.
- So a pod having a worker name assigned (scheduling) is *not* the
  same as being ready for traffic — node assignment happens early,
  before the pod even starts; readiness is set later, only once the
  readiness probe passes.

**kubelet's three core responsibilities, summarized:**
1. Starts containers for pods scheduled to its node.
2. Restarts failed containers within their existing pod.
3. Continuously reports pod/container status and a node heartbeat to the
   control plane, via the API server.

---

## Worker = Node
- "Worker" and "node" mean the same machine — one that runs pods.
- A **cluster** = the control plane + all worker nodes together.
- Each worker node runs its own **kubelet** — one per node, not running
  inside a pod.

## Placement Control: Affinity / Anti-Affinity
- By default, the scheduler decides placement itself and tends to spread
  pods across different nodes.
- This can be controlled explicitly: require pods to stay on different
  nodes, or restrict them to specific nodes — called **affinity**
  (attract to certain nodes) and **anti-affinity** (keep away from each
  other or certain nodes).

## `kind` — the object type field
- Every object record in etcd carries a `kind` field saying what it is:
  `Pod`, `ReplicaSet`, `Deployment`, `Node`, `Service`, etc. This is the
  same `kind:` you write at the top of a YAML manifest.

---

## EKS Node Groups — how worker machines actually join the cluster
- A **node group** is an **AWS/EKS-side concept, not a Kubernetes
  object**. It lives on the AWS side, as part of the EKS service — it is
  not something that shows up as a `kind` in etcd.
- You never create or touch EC2 instances by hand for this. The flow:
  1. Create the EKS cluster (this sets up the control plane only — API
     server, etcd, scheduler, controller manager).
  2. Add a **node group** to it — pick the EC2 instance type and a
     count (e.g. 2 machines).
  3. EKS itself launches those EC2 machines and joins them to the
     cluster for you.
- **How a machine actually "joins":** each EC2 machine in the node
  group boots with the cluster's API server address and an AWS IAM
  role baked in. Its **kubelet** starts up and calls the API server to
  register itself. The API server checks the IAM role, and — once
  accepted — writes a **Node record** (`kind: Node`) for it into etcd.
  Only from that point does the scheduler see it as available.
- So: **node group** = the AWS-side grouping of the underlying EC2
  machines. **Node** (`kind: Node`) = the Kubernetes-side record that
  appears in etcd once that machine's kubelet has registered. The
  Deployment file never mentions machines at all — it only says what to
  run and how many; which physical machines exist is decided entirely
  by the node group, a separate, one-time cluster setup step.

```
   AWS / EKS side                    Kubernetes side (etcd)
 +-------------------+
 | EKS cluster        |
 |  +---------------+ |
 |  |  Node Group    | |   EC2 machine boots,
 |  | (instance type,| |   kubelet registers -->  +------------------+
 |  |  count: 2)     | |   with the API server     | kind: Node       |
 |  +-------+--------+ |                           | name: w1, w2     |
 +----------|----------+                           +------------------+
            v
   EKS launches the EC2 machines for you
   (you never touch EC2 directly)
```

---

## Node Lifecycle Controller — what happens when a whole worker goes silent
- Lives inside the **controller manager**, alongside the Deployment and
  ReplicaSet controllers. Its only job: watch every worker's heartbeat.
- Each worker's **kubelet** pushes its own heartbeat to the API server
  every few seconds (free CPU/memory + "I'm alive"), which updates that
  worker's `kind: Node` record in etcd. The controller never calls a
  kubelet directly — it only reads that record, through the API server.

```
 kubelet ──pushes heartbeat──► API server ──writes──► etcd (kind: Node)
                                                           |
                      Node Lifecycle Controller ──reads────+
                      (watches how stale each Node's
                       heartbeat timestamp is)
```

- If a worker's heartbeat goes stale (default ~40s), the sequence is:
  1. **Mark not ready** — the controller writes "not ready" into that
     worker's `kind: Node` record, and adds a **taint** (a "keep new pods
     away" tag) to it — both in etcd, via the API server. The Node
     record itself is **not deleted**, just tagged.
  2. The scheduler reads that taint and stops placing new pods there.
  3. **Wait out a grace period** (default ~5 minutes).
  4. **Evict** — only now does the controller delete the **pod
     records** that were assigned to that worker (via the API server).
     It deletes the Pod records, never the Node record.
- What it does **not** do: it never replaces the missing machine, and it
  never deletes the worker's own Node record. Those are separate jobs:
  - Replacing the machine → the **node group** (AWS/EKS side) — it
    notices the count dropped below "desired" and launches a new EC2
    instance, whose kubelet then registers itself, creating a fresh
    `kind: Node` record.
  - Removing the old Node record entirely (once AWS confirms the EC2
    instance is actually gone) → a separate **cloud controller**, which
    checks with AWS, not something the Node Lifecycle Controller does.
- After eviction, the normal loop resumes: the **ReplicaSet controller**
  sees the pod count has dropped, writes fresh pod records with a blank
  worker field, the **scheduler** assigns them to a healthy worker
  (possibly the replacement machine once it's joined), and that worker's
  kubelet starts them.

---

## kubelet — the full list of responsibilities

```
          kubelet  (one per worker node, never inside a pod)
             |
   +---------+---------+---------+---------+---------+
   v         v         v         v         v         v
Register   Start    Restart    Run       Report    Clean up
 worker   containers  failed   probes   status +   (stop
 (Node    for pods  containers (liveness /heartbeat  leftover
 record)  assigned            readiness) (per pod   containers,
                     (local,              + per      free CPU/
                      same pod)           worker)    memory)
```

Pulling together everything kubelet does, in one place:
1. **Registers its own worker** — on first boot, calls the API server
   to create its worker's `kind: Node` record (after an IAM/role check).
2. **Starts containers** for any pod record carrying its worker's name.
3. **Restarts failed containers**, inside the same pod — purely local,
   no other component involved.
4. **Runs the health probes** (liveness + readiness) against the app's
   own health endpoint, on a schedule.
5. **Reports status continuously**, through the API server:
   - **Per-pod status** (running / failed / ready), so e.g. if one
     pod's container crashes, kubelet marks that one pod's record as
     not ready/failed in etcd — the other pods of the same Deployment
     are untouched and keep serving traffic.
   - **Per-worker heartbeat** (free CPU/memory + alive signal) — this is
     a worker-level signal, separate from any individual pod's status.
6. **Cleans up** — when a pod is deleted (by the ReplicaSet controller)
   or has failed, kubelet is what actually stops the leftover containers
   and frees that worker's CPU/memory. (Exception: if the *entire*
   worker has died, nothing can clean up locally — the machine itself
   is gone.)

---

## How a live request actually reaches a Pod (Service + EndpointSlice + Gateway)
A common confusion: does a real user request pass through the control
plane / API server / etcd on its way to a pod? **No — never.** The
control plane only holds the *configuration*; it never sits in the path
of live traffic.

- A **Service** object is just a pointer/rule, stored in etcd like
  anything else: a name, a **selector** label (e.g. `app: api`), and a
  port. It does no work itself — think of the selector as a saved
  search query ("find pods labelled `app: api`"), not something that
  runs per request.
- Something has to continuously *run* that query and track which of
  those pods are currently ready. That's the **EndpointSlice
  controller** (another controller living in the controller manager).
  It watches Services and pod readiness status, and whenever something
  changes, it recomputes and writes an **EndpointSlice** object — a
  simple map of "this Service → these ready pods' private IPs" — into
  etcd, via the API server.
- The **Gateway** is a real running program (a proxy, e.g. Envoy/NGINX
  under the hood), running as pods on the worker nodes. On startup it
  asks the API server for the current HTTPRoutes + EndpointSlices, then
  keeps a **long-lived watch connection** open. It is **push-based**:
  whenever an EndpointSlice changes, the API server pushes that change
  down the open connection, and the Gateway updates its own in-memory
  copy immediately. No polling, and it never touches etcd directly —
  only ever through the API server, and only to get notified, not once
  per request.

```
 EndpointSlice Controller ──writes──► etcd (via API server)
 (matches Service selector              |
  against ready pods,                   | API server PUSHES
  rebuilds the list on                  | the change down every
  every pod-readiness change)           | open watch connection
                                         v
                              Gateway (proxy pods on worker nodes)
                              keeps a live in-memory copy of:
                              - HTTPRoute path rules
                              - EndpointSlice (ready pod IPs)
```

- **The actual request path — control plane is never touched:**

```
 Internet -> Load Balancer -> Gateway -> (matches path using its
                                           in-memory HTTPRoute copy,
                                           picks a ready pod IP from
                                           its in-memory EndpointSlice
                                           copy, e.g. round robin)
                                        -> forwards straight to that Pod
```

- So per request, the Gateway does zero lookups against etcd or the API
  server — it only reacts to a push when the pod list actually changes.
  The Service's real value is indirection: the HTTPRoute only needs to
  name the Service once; which actual pod IPs that resolves to can
  change freely underneath, without ever touching the HTTPRoute itself.
- One more use for a Service, inside the cluster: when one pod calls
  another by the Service's stable name (not from outside, via the
  Gateway), **kube-proxy** on that node is what spreads the call across
  the ready pods — a separate mechanism from the Gateway's own in-memory
  routing, but reading the same underlying EndpointSlice data.

---

## Kubernetes DNS (CoreDNS) — how one Service finds another by name
- **The problem:** pod IPs change every time a pod is replaced, so no
  pod can hard-code another pod's IP. A Service gives a *fixed* IP, but
  it's still just a number (e.g. `10.96.4.7`) — nobody wants to
  hard-code that either.
- **The fix:** every Service also gets a **DNS name** (its own object
  name, e.g. `redis`, or `redis.<namespace>` across namespaces). Code
  just does a normal DNS lookup on that name — no labels or selectors
  involved on the calling side.
- **CoreDNS** is what answers that lookup. It is **not** one of the four
  control-plane parts — it's an **add-on**, running as ordinary pods
  (its own Deployment, usually 2 replicas for redundancy) on the worker
  nodes, in the `kube-system` namespace, scheduled like any other pod.
- Those CoreDNS pods sit behind their own Service, conventionally called
  `kube-dns`, with its own fixed IP. Every other pod is configured (at
  creation) to use that one fixed IP as its DNS server.
- CoreDNS works the same watch-then-push way as the Gateway: it asks
  the API server for the full list of Services once, then keeps a
  long-lived watch open. Any Service change is pushed straight to it,
  and it keeps an in-memory table: **Service name → fixed virtual IP**.
  It never touches etcd directly, and it only needs the name + IP — not
  the selector (that stays with the Service, used only by the
  EndpointSlice controller).

```
┌────────────┐
│ API server │
└────────────┘
      |  watches Service records (name + fixed IP)
      |  pushes updates down an open watch
      v
┌──────────────────────────┐
│ CoreDNS pods             │
│ (x2, in kube-system,     │
│ behind kube-dns Service) │
└──────────────────────────┘
      |  keeps an in-memory table:
      |  Service name -> fixed virtual IP
```

- The Service's virtual IP itself: when the Service is created, the
  **API server** picks a free address from a reserved internal range
  and writes it into the Service record in etcd. It belongs to no
  machine or pod — it's purely virtual, and fixed for the Service's
  whole lifetime. `kube-dns`'s own IP is assigned the exact same way.

### kube-proxy — what actually makes the virtual IP work
- **kube-proxy** is a separate small program from kubelet, running on
  **every worker node**. It watches the API server for Services and
  EndpointSlices (same watch-then-push pattern), and writes local
  **network rules** on its own node — it never carries traffic itself,
  it only sets up the rules that redirect it.
- The rule says: anything sent to this Service's virtual IP gets
  rewritten to one ready pod's real IP, picked from that Service's
  EndpointSlice.

### The full pod-to-pod call, step by step (e.g. API pod → Redis)

```
[1] App pod    --asks 'redis'-->   kube-dns (CoreDNS)
                <--Service's fixed virtual IP--

[2] App pod    --sends request to that virtual IP-->

[3] kube-proxy (on the SAME worker as the app pod)
    intercepts it via local network rules, built from
    the EndpointSlice list (pushed by the API server)

[4] rule rewrites destination -> a real, ready Redis pod IP
    --> request delivered; reply returns the same path
```

- **Comparing this to external/incoming traffic:** the Gateway skips
  step 1 and 2 entirely — it reads the EndpointSlice directly and never
  goes through DNS or the Service IP at all. **Pod-to-pod traffic is
  the one case that genuinely uses both objects**: the Service supplies
  the stable name + virtual IP (via DNS), and the EndpointSlice (via
  kube-proxy) supplies the real, ready pod IP behind it.
- None of this — DNS lookup, the Service IP hop, or kube-proxy's
  rewrite — ever touches the control plane's API server per request;
  all of it runs from each component's own in-memory copy, refreshed
  only by pushes when something actually changes.

---

## Scaling — the Horizontal Pod Autoscaler (HPA)
- **The problem:** a fixed replica count (e.g. 3) is either wasteful at
  low traffic or too few at peak traffic. Someone/something needs to
  add and remove pods automatically, within limits you set.
- **HorizontalPodAutoscaler (HPA)** is its own Kubernetes object — a
  separate YAML, not a field inside the Deployment — that points at a
  target Deployment and sets a **minimum**, a **maximum**, and a target
  (e.g. 70% CPU). "Horizontal" = more pods, not bigger pods (that would
  be vertical scaling, a different object).
- **Metrics Server** is the add-on that actually measures usage: every
  **kubelet** reports each of its pods' CPU/memory usage, and the
  Metrics Server aggregates it.
- The **HPA controller** (in the controller manager) checks that
  aggregated usage against the HPA object's target every ~15 seconds.
  If usage is over target, it raises the replica count; if it's been
  under target for a while (a cooldown, so a brief dip doesn't shrink
  it immediately), it lowers the count — **never below the minimum,
  never above the maximum**.
- **Important rule:** once an HPA is attached to a Deployment, remove
  the `replicas:` field from the Deployment manifest itself — otherwise
  every `kubectl apply` of the Deployment resets the count back to that
  fixed number and fights the autoscaler. Put your old fixed number in
  as the HPA's `minReplicas` instead.
- **Crucially, the HPA controller never creates or kills a single pod
  itself.** It only edits one number — the replica count — on the
  Deployment object. Everything after that is the exact same chain as
  any other scale change: the Deployment passes the new count to its
  **ReplicaSet**, which creates/deletes pod records, the **scheduler**
  assigns workers to any new ones, and those workers' **kubelets**
  start them.
- Best practice (also confirmed by Kubernetes docs, e.g. Google's GKE
  guide): keep the HPA in its **own file** (e.g. `app-hpa.yaml`
  alongside `app-deployment.yaml`), since the Deployment changes often
  (new image each release) while the autoscaler rarely changes — though
  both can live in one file too, separated by `---`, if you prefer.

```
kubelets (every worker)
      |  reports CPU/memory usage per pod
      v
Metrics Server
(aggregates usage)
      |  current CPU %
      v
HPA Controller
checks every ~15s against the
HorizontalPodAutoscaler object
(min: 3, max: 8, target: 70% CPU)
      |  if over target: raises the Deployment's replica count
      |  if under target (after a cooldown): lowers it
      v   (never below min, never above max)
```

```
┌──────────────────┐                ┌──────────────────────┐         ┌────────────┐               ┌──────┐
│ HPA object       │ -edits count-> │ Deployment           │ -owns-> │ ReplicaSet │ -owns (x N)-> │ Pods │
│ (min/max/target) │                │ replicas: set by HPA │         │            │               │      │
└──────────────────┘                └──────────────────────┘         └────────────┘               └──────┘
```

- **Who creates the ReplicaSet object?** Still the **Deployment** — it
  creates the ReplicaSet exactly once, on first apply, same as without
  an HPA. The HPA never creates a ReplicaSet; it only ever changes the
  replica *count* that the Deployment already owns.

### The second autoscaler: scaling the workers themselves (Cluster Autoscaler)
- **The gap the HPA alone can't fill:** the HPA only adds *pods*. If
  every worker node is already full (no free CPU/memory left), a new
  pod record still gets created, but the **scheduler** can't find any
  node with room for it. The pod just sits there — it does **not**
  start running.
- That pod's status becomes **`Pending`**, with a reason the scheduler
  writes onto the pod's own record (through the API server):
  `Unschedulable`, with a message like *"0 of 3 nodes are available: 3
  Insufficient cpu."* This is a completely separate signal from the
  HPA — it's the scheduler reporting failure, not success.
- A **second, independent autoscaler** exists for exactly this case —
  on AWS it's usually **Cluster Autoscaler** or **Karpenter**. It is
  **not part of your app's YAML files at all** — it's installed once
  into the cluster as a cluster-wide add-on, configured with a
  min/max worker count for your node group (EKS concept, not a
  Kubernetes `kind`).
- **The two autoscalers never talk to each other directly.** They
  communicate only indirectly, through pod records:
  1. The **HPA** raises the Deployment's replica count → a new pod
     record is created.
  2. The **scheduler** tries to place it, finds no node with enough
     free CPU, and marks it `Pending` / `Unschedulable`.
  3. The **Cluster Autoscaler** watches for exactly that condition —
     a `Pending` pod that *would* fit if one more node existed — and
     asks AWS to add one more machine to the node group (up to its
     configured maximum).
  4. The new EC2 machine boots, its **kubelet** registers it as a
     worker (same registration flow as any other node), and the
     scheduler then places the waiting pod there.
- **Avoiding double-adds:** the Cluster Autoscaler also checks the
  node group's own numbers (desired vs. already-registered machines).
  If a machine is already on the way up for an earlier trigger, it
  waits instead of requesting a second one.
- In short: **the HPA scales pods (within a node), the Cluster
  Autoscaler scales nodes (within a node group)** — and a `Pending`
  pod is the handoff signal between them.

```
+-------------------+            +---------------+               +----------------------+          +-------------+           +------------------+
| Pod record        | -no room-> | Scheduler     | -watched by-> | Cluster Autoscaler   | -calls-> | AWS         | -starts-> | kubelet          |
| created (count+1) |            | marks Pending |               | watches Pending pods |          | adds 1 node |           | registers worker |
+-------------------+            +---------------+               +----------------------+          +-------------+           +------------------+
```

---

## CI/CD — explicitly out of scope here
CI/CD (e.g. Bitbucket Pipelines, GitHub Actions) is **not part of
Kubernetes** — it runs entirely outside the cluster. The pipeline
builds an image and pushes it to a registry (e.g. ECR); its very last
step typically just tells the **API server** to update a Deployment's
image (e.g. `kubectl set image` or a new `kubectl apply`). That one API
call is the only point where CI/CD and Kubernetes meet — everything
before that is outside these notes.

---

## Topics covered
Desired state · Pods · Deployments & ReplicaSets · Services ·
Namespaces · ConfigMaps & Secrets · Gateway/HTTPRoute · Health probes ·
Container vs. pod failure · Control plane (API server, etcd, scheduler,
controller manager) · EKS Node Groups · Node Lifecycle Controller ·
kubelet's full responsibilities · Service + EndpointSlice + Gateway
request path · Kubernetes DNS (CoreDNS) + kube-proxy · Horizontal Pod
Autoscaler
