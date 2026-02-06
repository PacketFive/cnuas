# Cnuas Virtual Switch Design Document

## 1. Overview

The Cnuas Virtual Switch (`cnuas-vswitchd`) is a standalone C daemon running on the host OS. It emulates a **Data Center Top-of-Rack (TOR) switch** inspired by Open Compute Project (OCP) networking designs. It multiplexes two distinct fabric types over the same port infrastructure:

- **RoCEv2 (RDMA over Converged Ethernet v2)**, UDP/IP-encapsulated RDMA over a lossless Ethernet fabric
- **InfiniBand**, native IB frames routed by Local Identifier (LID)

> **Scope note.** This switch is the NIC fabric only (RoCEv2 and
> InfiniBand). GPU-to-GPU traffic uses a separate fabric, see
> [CnuasLink Switch Design](CnuasLink_Switch_Design.md). CnuasCCL may
> optionally fall back to this switch's RoCE transport when CnuasLink is
> unavailable, but the two daemons are independent.

The switch provides a **lossless Ethernet environment** for RoCEv2 by implementing the three pillars of Data Center Bridging (DCB):

| DCB Feature | Standard | Purpose |
|---|---|---|
| **Priority Flow Control (PFC)** | IEEE 802.1Qbb | Per-priority PAUSE to prevent buffer overflow |
| **Enhanced Transmission Selection (ETS)** | IEEE 802.1Qaz | Bandwidth allocation per Traffic Class |
| **Explicit Congestion Notification (ECN)** | RFC 3168 | Mark (don't drop) packets on congestion |

### 1.1 Port Layout, 10-Port Fixed Configuration

The switch has a **fixed 10-port layout** with three distinct port roles:

| Port(s) | Role | Protocol | Description |
|---|---|---|---|
| **0, 7** | `FABRIC` | RoCEv2 + InfiniBand | Connect to VMs (RoCE-IB-vNICs) or to another TOR switch for rack aggregation |
| **8** | `UPLINK` | Ethernet only | Connect to upstream network / Internet gateway |
| **9** | `CONSOLE` | Observability | Dedicated OpenTelemetry telemetry export port |

```
#define CNUAS_NUM_FABRIC_PORTS   8   /* Ports 0-7: RoCEv2 / IB fabric */
#define CNUAS_UPLINK_PORT        8   /* Port 8:    Ethernet uplink    */
#define CNUAS_CONSOLE_PORT       9   /* Port 9:    Observability      */
#define CNUAS_TOTAL_PORTS       10
```

Each port role carries its own constraints.

- FABRIC ports (0 to 7) support `STRICT_ETH`, `STRICT_IB`, or `AUTO` mode, with
  full DCB (PFC/ETS/ECN) support. They can carry VM connections or inter-switch
  (TOR to TOR) links.
- UPLINK port (8) is fixed in `STRICT_ETH` mode. It carries no IB and does
  standard L2/L3 forwarding to external networks, with no PFC, so upstream is
  best effort.
- CONSOLE port (9) is not a data-plane port. It emits OpenTelemetry telemetry
  (metrics, traces, logs) over OTLP/gRPC or OTLP/HTTP to an external
  collector.

### 1.2 TOR-to-TOR Aggregation (OCP Rack Interconnect)

Two Cnuas switches can be connected together to form a **two-rack aggregated fabric**, mirroring how OCP TOR switches interconnect:

```mermaid
flowchart LR
    subgraph RA["Rack A"]
        SA["TOR Switch A"]
        A0["Port 0<br/>VM A0"]
        A1["Port 1<br/>VM A1"]
        A2["Port 2<br/>VM A2"]
        A3["Port 3<br/>VM A3"]
        A4["Port 4<br/>VM A4"]
        A5["Port 5<br/>VM A5"]
        A6["Port 6<br/>ISL"]
        A7["Port 7<br/>ISL"]
        A8["Port 8<br/>Uplink - Internet"]
        A9["Port 9<br/>Console - OTel"]
        SA --- A0 & A1 & A2 & A3 & A4 & A5 & A6 & A7 & A8 & A9
    end
    subgraph RB["Rack B"]
        SB["TOR Switch B"]
        B0["Port 0<br/>VM B0"]
        B1["Port 1<br/>VM B1"]
        B2["Port 2<br/>VM B2"]
        B3["Port 3<br/>VM B3"]
        B4["Port 4<br/>VM B4"]
        B5["Port 5<br/>VM B5"]
        B6["Port 6<br/>ISL"]
        B7["Port 7<br/>ISL"]
        B8["Port 8<br/>Uplink - Internet"]
        B9["Port 9<br/>Console - OTel"]
        SB --- B0 & B1 & B2 & B3 & B4 & B5 & B6 & B7 & B8 & B9
    end
    A6 === B6
    A7 === B7
    classDef blue fill:#dbeafe,stroke:#1e40af,color:#1e3a8a
    classDef green fill:#dcfce7,stroke:#166534,color:#14532d
    classDef amber fill:#fef3c7,stroke:#b45309,color:#78350f
    class SA,SB blue
    class A0,A1,A2,A3,A4,A5,B0,B1,B2,B3,B4,B5 green
    class A6,A7,B6,B7 amber
```

In this topology:
- **Ports 0, 5** on each switch connect to VMs (6 VMs per rack, 12 total)
- **Ports 6 and 7** are **inter-switch links (ISLs)** connecting the two TOR switches (2 links for redundancy/bandwidth)
- Frames destined for a VM on the remote rack are forwarded across the ISL
- The switch treats ISL ports identically to VM ports, no special ISL logic is needed. The FDB/LFT naturally learns that remote MACs/LIDs are reachable via the ISL port

For InfiniBand, the LFT on each switch must have entries pointing remote LIDs
to the ISL port or ports. For Ethernet, MAC learning across the ISL works
automatically.

Link aggregation across the ISL is an optional v2 feature. Ports 6 and 7 could be
bonded into a LAG for increased bandwidth and failover. For v1 they operate as
independent links with static FDB and LFT entries.

---

## 2. Architecture Overview

```mermaid
flowchart TB
    subgraph HOST["cnuas-vswitchd host"]
        CP["Control Plane<br/>mgmt.sock<br/>JSON management"]
        subgraph DP["Data Plane"]
            P0["Port 0"]
            P1["Port 1"]
            P2["Port 2"]
            P3["Port 3"]
            P4["Port 4"]
            P5["Port 5"]
            P6["Port 6"]
            P7["Port 7"]
            CLASS["Frame Classifier<br/>Ethernet or IB LRH"]
            IB["IB Pipeline<br/>LID routing"]
            ETH["RoCEv2/Eth Pipeline<br/>MAC/VLAN + DCB"]
            P8["Port 8<br/>Ethernet uplink"]
            P9["Port 9<br/>Observability"]
            P0 & P1 & P2 & P3 & P4 & P5 & P6 & P7 --> CLASS
            CLASS --> IB
            CLASS --> ETH
            P8 --> ETH
            P9 --> OTEL["OTel export"]
        end
    end
    P8 --> UP["Upstream network<br/>Internet or gateway"]
    OTEL --> COL["OpenTelemetry Collector<br/>Jaeger / Prometheus"]
    classDef blue fill:#dbeafe,stroke:#1e40af,color:#1e3a8a
    classDef green fill:#dcfce7,stroke:#166534,color:#14532d
    classDef amber fill:#fef3c7,stroke:#b45309,color:#78350f
    classDef indigo fill:#e0e7ff,stroke:#3730a3,color:#1e1b4b
    class CP blue
    class P0,P1,P2,P3,P4,P5,P6,P7,P8,P9 green
    class CLASS,IB,ETH amber
    class COL,OTEL indigo
```

---

## 3. Wire Protocol, Socket Framing

### 3.1 Socket Type

Each port uses a **`SOCK_SEQPACKET`** UNIX domain socket.

**Rationale:**
- Preserves message boundaries (each `send()` = one frame), unlike `SOCK_STREAM`
- No need for a length-prefix framing layer, the kernel guarantees atomic message delivery
- Behaves like a datagram but is connection-oriented (we know when an endpoint disconnects)

### 3.2 Frame Envelope

Every message on the wire is a **raw L2 frame**, either an Ethernet frame or an IB LRH frame. There is no additional wrapper or header added by the transport. The switch classifies based on the first bytes of the raw payload.

```mermaid
flowchart TB
    MSG["SOCK_SEQPACKET Message"] --> FRAME["Bytes 0..N<br/>Raw L2 frame"]
    FRAME --> KIND["Ethernet frame<br/>or IB LRH frame"]
    MSG --> MAX["Max frame size<br/>9216 bytes jumbo"]
    classDef blue fill:#dbeafe,stroke:#1e40af,color:#1e3a8a
    classDef green fill:#dcfce7,stroke:#166534,color:#14532d
    class MSG blue
    class FRAME,KIND,MAX green
```

### 3.3 Socket Path Convention

```
/var/run/cnuas/port_0.sock .. port_7.sock  - Fabric ports (RoCEv2/IB)
/var/run/cnuas/port_8.sock                 - Uplink port (Ethernet only)
/var/run/cnuas/mgmt.sock                   - Control plane management socket
```

Port 9 (Console) does not use a UNIX data-plane socket. It exports telemetry via OTLP (see §15).

---

## 4. Frame Classification (Multiplexing)

When a frame arrives on any port, the switch must determine if it is Ethernet or InfiniBand. The classification is based on the **port mode** and the **frame's first bytes**.

### 4.1 Port Modes

| Mode | Behavior |
|---|---|
| `STRICT_ETH` | All frames treated as Ethernet. Non-Ethernet frames are dropped and counted. |
| `STRICT_IB` | All frames treated as InfiniBand LRH. Non-IB frames are dropped and counted. |
| `AUTO` | Inspect first bytes to classify. See §4.2. |

### 4.2 AUTO Classification Heuristic

InfiniBand LRH (Local Routing Header) is 8 bytes:

```
Bits [0:3]   = Version (0x0 for IB)
Bits [4:7]   = VL (Virtual Lane)
Bits [8:11]  = LVer (Link Version, 0x0)
Bits [12:13] = SL (Service Level)
Bits [14:15] = Reserved (0b00)
Bits [16:27] = DLID (Destination LID)
Bits [28:31] = Reserved (0b0000)
Bits [32:36] = Packet Length (in 4-byte words)
...
Bits [48:63] = SLID (Source LID)
```

Ethernet frames start with a 6-byte Destination MAC address.

**Classification algorithm:**

```mermaid
flowchart TD
    START["Classify incoming frame"] --> MODE{"Port mode?"}
    MODE -->|STRICT_ETH| ETH["Ethernet pipeline"]
    MODE -->|STRICT_IB| IB["IB pipeline"]
    MODE -->|AUTO| BYTE["Read frame byte 0"]
    BYTE --> VER["Extract IB version"]
    VER --> CHECK{"Version is 0x0<br/>and length >= 8?"}
    CHECK -->|Yes| LRH["Validate LRH<br/>reserved fields"]
    LRH --> IB
    CHECK -->|No| ETH
    classDef blue fill:#dbeafe,stroke:#1e40af,color:#1e3a8a
    classDef green fill:#dcfce7,stroke:#166534,color:#14532d
    classDef amber fill:#fef3c7,stroke:#b45309,color:#78350f
    class START,BYTE,VER blue
    class ETH,IB green
    class MODE,CHECK,LRH amber
```

> **Note:** In a real switch this heuristic would be more involved. For our educational platform, the clear separation of port modes plus the version-field check is sufficient and keeps the code readable.

---

## 5. InfiniBand Pipeline

### 5.1 LRH-Based Routing

The IB pipeline extracts the **Destination LID (DLID)** from the LRH (bits 16, 27) and looks it up in the **LID Forwarding Table (LFT)**.

```c
struct ib_lft_entry {
    uint16_t    dlid;       /* Destination LID */
    uint8_t     out_port;   /* Egress port number */
};
```

The LFT is a simple array indexed by LID (LIDs are 16-bit, but the educational switch can limit to a configurable max, e.g., 256 entries).

### 5.2 IB Forwarding Logic

```mermaid
flowchart TD
    PARSE["Parse LRH<br/>extract DLID and SLID"] --> LOOKUP["Lookup DLID in LFT"]
    LOOKUP -->|HIT| FWD["Forward frame<br/>to out_port"]
    LOOKUP -->|MISS| DROP["Drop frame<br/>increment counter"]
    PARSE --> LEARN["Optional learn SLID<br/>to ingress port"]
    classDef blue fill:#dbeafe,stroke:#1e40af,color:#1e3a8a
    classDef green fill:#dcfce7,stroke:#166534,color:#14532d
    classDef red fill:#fee2e2,stroke:#b91c1c,color:#7f1d1d
    class PARSE,LOOKUP,LEARN blue
    class FWD green
    class DROP red
```

### 5.3 IB Virtual Lanes

The LRH contains a 4-bit Virtual Lane (VL) field. The switch respects VL15 as the management VL (always forwarded, never blocked by flow control). Other VLs map to internal queues for future QoS extensions.

---

## 6. RoCEv2 / Ethernet Pipeline

### 6.1 Frame Format (RoCEv2)

| Field | Size / value | Notes |
|---|---:|---|
| Dst MAC | 6 bytes | Destination Ethernet MAC |
| Src MAC | 6 bytes | Source Ethernet MAC |
| 802.1Q Tag | 4 bytes | Optional VLAN tag |
| EtherType | `0x0800` | IPv4 |
| IP Header | 20 bytes | Carries ECN bits |
| UDP | 8 bytes | Destination port `4791` |
| IB | Variable | BTH and payload |

- **802.1Q VLAN Tag** (optional, 4 bytes): Contains the 3-bit **PCP (Priority Code Point)** field used by PFC and ETS.
- **EtherType** `0x0800` = IPv4 (RoCEv2 rides over IP).
- **UDP destination port** `4791` = IANA-assigned RoCEv2 port.
- **IP Header** carries the **ECN** bits (bits 6, 7 of the TOS/DSCP byte).

### 6.2 MAC Forwarding Table

```c
struct mac_fdb_entry {
    uint8_t     mac[6];     /* MAC address */
    uint16_t    vlan_id;    /* VLAN ID (0 = untagged) */
    uint8_t     out_port;   /* Egress port number */
    uint32_t    age;        /* Aging timer (seconds since last seen) */
};
```

**Forwarding logic:**
```mermaid
flowchart TD
    PARSE["Parse Ethernet header<br/>Dst MAC and VLAN"] --> LOOKUP["Lookup MAC + VLAN<br/>in FDB"]
    LOOKUP -->|HIT| FWD["Forward to out_port"]
    LOOKUP -->|MISS| FLOOD["Flood in same VLAN<br/>except ingress"]
    PARSE --> LEARN["Learn Src MAC<br/>to ingress port"]
    PARSE --> VLAN{"VLAN tagged?"}
    VLAN -->|Yes| PCP["Extract PCP<br/>for QoS"]
    VLAN -->|No| SKIP["Skip QoS priority<br/>classification"]
    classDef blue fill:#dbeafe,stroke:#1e40af,color:#1e3a8a
    classDef green fill:#dcfce7,stroke:#166534,color:#14532d
    classDef amber fill:#fef3c7,stroke:#b45309,color:#78350f
    class PARSE,LOOKUP,LEARN blue
    class FWD,PCP green
    class FLOOD,VLAN,SKIP amber
```

### 6.3 Broadcast & Multicast

- **Broadcast** (`FF:FF:FF:FF:FF:FF`): Flood to all ports in the same VLAN (except ingress).
- **Multicast**: Flood to all ports (no IGMP snooping in v1).

---

## 7. Data Center Bridging (DCB), Lossless Ethernet

### 7.1 Priority Flow Control (PFC), IEEE 802.1Qbb

PFC enables per-priority PAUSE, allowing the switch to halt traffic on a specific priority class without affecting other priorities. This is the foundation of lossless Ethernet for RoCEv2.

#### 7.1.1 Priority Model

The 802.1Q PCP field (3 bits) defines 8 priorities (0, 7). Typically, RoCEv2 traffic is assigned to **priority 3** or **priority 4** (configurable). PFC is enabled only on the priorities carrying RDMA traffic.

#### 7.1.2 Per-Priority Queues

Each port maintains **8 ingress queues** (one per priority):

```c
#define CNUAS_NUM_PRIORITIES  8

struct pfc_queue {
    uint8_t     priority;           /* 0-7 */
    uint32_t    buffer_size;        /* Max bytes in this queue */
    uint32_t    occupancy;          /* Current bytes in queue */
    uint32_t    xoff_threshold;     /* Send PAUSE when occupancy >= this */
    uint32_t    xon_threshold;      /* Send un-PAUSE when occupancy <= this */
    bool        paused_by_peer;     /* We received PAUSE from peer for this priority */
    bool        pause_sent;         /* We sent PAUSE to peer for this priority */
};

struct port_queues {
    struct pfc_queue pfc[CNUAS_NUM_PRIORITIES];
};
```

#### 7.1.3 PFC PAUSE Frame Format

PFC uses a standard Ethernet MAC Control frame:

```
Dst MAC:     01:80:C2:00:00:01 (reserved multicast)
Src MAC:     <port MAC>
EtherType:   0x8808 (MAC Control)
Opcode:      0x0101 (PFC)
Priority Enable Vector: 8-bit bitmap (one bit per priority)
Time[0..7]:  16-bit quanta per priority (pause duration)
```

#### 7.1.4 PFC State Machine (per port, per priority)

```mermaid
stateDiagram-v2
    [*] --> FLOWING
    FLOWING --> PAUSED: occupancy >= xoff_threshold
    PAUSED --> FLOWING: occupancy <= xon_threshold
    note right of PAUSED
        Send PFC PAUSE upstream
        time[priority] = 0xFFFF
    end note
    note left of FLOWING
        Send PFC PAUSE upstream
        time[priority] = 0x0000
    end note
```

When the switch **receives** a PFC PAUSE from an endpoint:
- Set `paused_by_peer = true` for the indicated priorities
- Stop transmitting frames of those priorities to that port
- Resume when time expires or a PAUSE with time=0 is received

### 7.2 Enhanced Transmission Selection (ETS), IEEE 802.1Qaz

ETS controls **bandwidth allocation** across Traffic Classes (TCs). It determines how the switch schedules frames from different priority queues for transmission on each port.

#### 7.2.1 Traffic Class Mapping

Each of the 8 priorities is mapped to one of 8 Traffic Classes (TC0, TC7):

```c
struct ets_config {
    uint8_t     prio_to_tc[CNUAS_NUM_PRIORITIES];  /* priority → TC mapping */
    uint8_t     tc_bandwidth[CNUAS_NUM_PRIORITIES]; /* % bandwidth per TC (must sum to 100) */
    enum {
        ETS_ALGO_STRICT,    /* Strict priority (always served first) */
        ETS_ALGO_ETS        /* Weighted bandwidth sharing */
    } tc_tsa[CNUAS_NUM_PRIORITIES];                 /* Transmission Selection Algorithm per TC */
};
```

#### 7.2.2 Scheduling Algorithm

The egress scheduler on each port:

1. **Strict-priority TCs** are served first (highest TC number = highest priority)
2. **ETS TCs** share remaining bandwidth according to `tc_bandwidth[]` weights using **Weighted Round Robin (WRR)**

```
Example configuration for RoCEv2:
    Priority 3 → TC3 (RDMA traffic)    - ETS, 50% bandwidth
    Priority 0 → TC0 (Best-effort)     - ETS, 50% bandwidth
    Priority 7 → TC7 (Network control) - Strict priority
```

### 7.3 Explicit Congestion Notification (ECN), RFC 3168

ECN allows the switch to **signal congestion without dropping packets**. This works in concert with PFC to create a fully lossless, congestion-aware fabric.

#### 7.3.1 ECN Bits in IP Header

The two ECN bits in the IP TOS/DSCP field:

| ECN Bits | Meaning |
|---|---|
| `00` | Not ECN-Capable Transport |
| `01` | ECN-Capable Transport (ECT(1)) |
| `10` | ECN-Capable Transport (ECT(0)) |
| `11` | Congestion Experienced (CE) |

#### 7.3.2 ECN Marking Logic

When a **RoCEv2 packet** (identified by UDP dst port 4791) passes through the switch:

```c
struct ecn_config {
    bool        enabled;                /* ECN marking enabled on this port */
    uint32_t    marking_threshold;      /* Queue depth (bytes) at which to start marking */
    uint32_t    marking_probability;    /* 0-100 (% chance of marking when above threshold) */
};
```

```mermaid
flowchart TD
    START["RoCEv2 packet<br/>UDP dst 4791"] --> ECN{"ECN enabled?"}
    ECN -->|No| FWD["Forward as-is"]
    ECN -->|Yes| CAP{"Packet ECN-capable?"}
    CAP -->|No| FWD
    CAP -->|Yes| THRESH{"Queue >= threshold?"}
    THRESH -->|No| FWD
    THRESH -->|Yes| PROB{"Marking probability hit?"}
    PROB -->|No| FWD
    PROB -->|Yes| MARK["Set ECN bits to CE<br/>receiver sends CNP"]
    MARK --> FWD2["Forward marked packet"]
    classDef blue fill:#dbeafe,stroke:#1e40af,color:#1e3a8a
    classDef green fill:#dcfce7,stroke:#166534,color:#14532d
    classDef amber fill:#fef3c7,stroke:#b45309,color:#78350f
    class START blue
    class FWD,FWD2 green
    class ECN,CAP,THRESH,PROB,MARK amber
```

#### 7.3.3 Interaction with PFC

ECN and PFC work together as a two-tier congestion management system:

```mermaid
flowchart LR
    ZERO["0<br/>Empty queue"] -->|Queue depth increasing| ECN["ECN threshold<br/>Start CE marking"]
    ECN --> PFC["PFC XOFF threshold<br/>Send PAUSE upstream"]
    PFC --> FULL["Buffer full<br/>Should never reach"]
    classDef green fill:#dcfce7,stroke:#166534,color:#14532d
    classDef amber fill:#fef3c7,stroke:#b45309,color:#78350f
    classDef red fill:#fee2e2,stroke:#b91c1c,color:#7f1d1d
    class ZERO green
    class ECN,PFC amber
    class FULL red
```

- **ECN** acts as an **early warning**, it tells the sender to slow down *before* buffers fill up.
- **PFC** acts as a **last resort**, if the sender doesn't slow down fast enough, PFC pauses the link to prevent any drops.

---

## 8. Per-Port Data Structures

```c
enum port_role {
    PORT_ROLE_FABRIC,       /* Ports 0-7: RoCEv2 + InfiniBand */
    PORT_ROLE_UPLINK,       /* Port 8:    Ethernet-only uplink */
    PORT_ROLE_CONSOLE       /* Port 9:    Observability (no data plane) */
};

enum port_mode {
    PORT_MODE_STRICT_ETH,
    PORT_MODE_STRICT_IB,
    PORT_MODE_AUTO
};

enum port_link_state {
    LINK_DOWN,
    LINK_UP
};

struct switch_port {
    /* Identity */
    uint8_t             port_id;
    enum port_role      role;               /* FABRIC, UPLINK, or CONSOLE */
    char                sock_path[256];     /* UNIX socket path */
    int                 listen_fd;          /* Listener socket fd */
    int                 conn_fd;            /* Connected endpoint fd (-1 if no endpoint) */

    /* Configuration (FABRIC and UPLINK only) */
    enum port_mode      mode;               /* UPLINK is always STRICT_ETH */
    enum port_link_state link_state;
    uint8_t             mac[6];             /* Port's own MAC address */

    /* DCB Configuration (FABRIC ports only) */
    bool                pfc_enabled[CNUAS_NUM_PRIORITIES]; /* Per-priority PFC enable */
    struct ets_config   ets;
    struct ecn_config   ecn;

    /* Queuing */
    struct port_queues  queues;

    /* Telemetry Counters */
    struct port_stats {
        uint64_t    rx_frames;
        uint64_t    tx_frames;
        uint64_t    rx_bytes;
        uint64_t    tx_bytes;
        uint64_t    rx_drops;           /* Frames dropped (unknown dest, full buffer, etc.) */
        uint64_t    tx_drops;
        uint64_t    pfc_pause_sent;     /* Number of PFC PAUSE frames sent */
        uint64_t    pfc_pause_received; /* Number of PFC PAUSE frames received */
        uint64_t    ecn_marked;         /* Packets marked with CE */
        uint64_t    classify_errors;    /* Frames that failed classification */
    } stats;
};
```

---

## 9. Event Loop Architecture

### 9.1 Single-Threaded epoll

The switch uses a **single-threaded `epoll` event loop**. This is chosen for:
- **Simplicity**, no locking, no race conditions, ideal for educational code
- **Sufficient performance**, the switch handles emulated traffic at software speeds, not line-rate hardware
- **Debuggability**, deterministic execution, easy to trace with `gdb`

```c
struct cnuas_switch {
    int                 epoll_fd;
    int                 mgmt_fd;            /* Management socket fd */
    struct switch_port  ports[CNUAS_TOTAL_PORTS];

    /* Forwarding Tables */
    struct mac_fdb      fdb;                /* MAC forwarding database */
    struct ib_lft       lft;                /* IB LID forwarding table */

    /* OpenTelemetry */
    struct otel_exporter *otel;             /* OTLP exporter (Port 9 console) */

    /* Global Config */
    char                run_dir[256];       /* Runtime directory for sockets */
    bool                running;            /* Main loop control */
};
```

### 9.2 Event Loop Pseudocode

```
1. Create epoll instance
2. Create 9 UNIX SOCK_SEQPACKET listener sockets (ports 0-8, skip port 9 console)
3. Create management listener socket
4. Initialize OpenTelemetry exporter (port 9 → OTLP endpoint)
5. Start periodic telemetry export timer (e.g., every 10s)
6. Add all listeners + timer fd to epoll
7. while (running):
     events = epoll_wait(epoll_fd, ...)
     for each event:
         if event.fd == mgmt_listener:
             accept new management connection
         elif event.fd == mgmt_client:
             handle_mgmt_command(fd)       → JSON parse & dispatch
         elif event.fd == port_listener:
             accept new endpoint connection  → "link up"
         elif event.fd == port_data:
             frame = recv(fd)
             if port.role == UPLINK:
                 forward via Ethernet pipeline only (no IB)
             else:
                 classify_and_forward(port, frame)
         elif event.fd == otel_timer:
             export_telemetry_otlp(otel)   → push metrics to collector
```

### 9.3 Connection Lifecycle (Port)

```mermaid
stateDiagram-v2
    [*] --> DISCONNECTED
    DISCONNECTED --> LINK_UP: endpoint connects
    LINK_UP --> DATA_EXCHANGE: data exchange
    DATA_EXCHANGE --> LINK_DOWN: endpoint disconnects
    LINK_DOWN --> [*]: fd closed or EOF
```

When an endpoint disconnects:
- Set port `link_state = LINK_DOWN`
- Flush all FDB entries learned on that port
- Reset PFC state for that port

---

## 10. Control Plane, Management API

> **Full reference:** See [Cnuas_Control_Plane.md](Cnuas_Control_Plane.md) for the complete control plane reference including all CLI commands, Web UI REST endpoints, configuration parameters, and operational workflows.

This section provides a summary of the management API. The control plane document is the authoritative reference.

### 10.1 Protocol

- Transport is a UNIX domain socket of type `SOCK_STREAM` at
  `/var/run/cnuas/mgmt.sock`.
- Encoding is newline delimited JSON, one object per line.
- The pattern is request and response; the client sends a command and the
  switch sends a reply.

### 10.2 Command Schema

#### 10.2.1 Query Port Status

```json
// Request
{"cmd": "port_status", "port": 0}

// Response
{
    "status": "ok",
    "port": 0,
    "link_state": "UP",
    "mode": "STRICT_ETH",
    "mac": "02:00:00:00:00:01",
    "stats": {
        "rx_frames": 15432,
        "tx_frames": 15100,
        "rx_bytes": 4523100,
        "tx_bytes": 4418000,
        "rx_drops": 3,
        "pfc_pause_sent": 12,
        "pfc_pause_received": 8,
        "ecn_marked": 42
    }
}
```

#### 10.2.2 Set Port Mode

```json
{"cmd": "set_port_mode", "port": 0, "mode": "STRICT_ETH"}
{"cmd": "set_port_mode", "port": 1, "mode": "STRICT_IB"}
{"cmd": "set_port_mode", "port": 2, "mode": "AUTO"}
```

#### 10.2.3 Set Link State

```json
{"cmd": "set_link_state", "port": 0, "state": "UP"}
{"cmd": "set_link_state", "port": 0, "state": "DOWN"}
```

#### 10.2.4 Configure PFC

```json
{"cmd": "set_pfc", "port": 0, "priorities": [3, 4], "enabled": true}
{"cmd": "set_pfc", "port": 0, "priorities": [0, 1, 2, 5, 6, 7], "enabled": false}
```

#### 10.2.5 Configure ETS

```json
{
    "cmd": "set_ets",
    "port": 0,
    "prio_to_tc": [0, 0, 0, 3, 3, 0, 0, 7],
    "tc_bandwidth": [50, 0, 0, 50, 0, 0, 0, 0],
    "tc_tsa": ["ets", "strict", "strict", "ets", "strict", "strict", "strict", "strict"]
}
```

#### 10.2.6 Configure ECN

```json
{"cmd": "set_ecn", "port": 0, "enabled": true, "marking_threshold": 32768, "marking_probability": 10}
```

#### 10.2.7 Manage Forwarding Tables

```json
// Add static MAC FDB entry
{"cmd": "fdb_add", "mac": "02:00:00:00:00:01", "vlan": 100, "port": 0}

// Delete MAC FDB entry
{"cmd": "fdb_del", "mac": "02:00:00:00:00:01", "vlan": 100}

// Dump MAC FDB
{"cmd": "fdb_dump"}

// Add IB LFT entry
{"cmd": "lft_add", "dlid": 1, "port": 0}

// Dump IB LFT
{"cmd": "lft_dump"}
```

#### 10.2.8 Dump All Telemetry

```json
{"cmd": "telemetry_dump"}

// Response: array of all port stats (same data exported via OpenTelemetry on port 9)
```

---

