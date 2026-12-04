# Network Setup

## Chosen Network
- Laptop hostname: `<hostname>`
- Wi-Fi or hotspot: `<network-name>`
- Laptop IP: `<ip-address>`
- Port: `8000`
- Base URL: `http://<ip-address>:8000`
- WebSocket URL: `ws://<ip-address>:8000/ws?token=<token>&proto=<json|custom>`

## Find the Laptop IP

### Windows
1. Open Command Prompt or PowerShell.
2. Run `ipconfig`.
3. Find the IPv4 Address under the active Wi-Fi or hotspot adapter.
4. Record only the IPv4 address, for example `192.168.137.10`.

### macOS
1. Open System Settings, Network.
2. Select the active Wi-Fi or hotspot interface.
3. Read the IP address shown.
4. Alternatively run `ipconfig getifaddr en0`.

### Linux
1. Open a terminal.
2. Run `hostname -I`.
3. Use the address for the active Wi-Fi or hotspot interface.

## Firewall Steps

### Windows
1. Allow Python or `uvicorn` through Private networks.
2. If needed, create an inbound rule for TCP port `8000`.
3. Keep the rule limited to the private demo network.

### macOS
1. Open System Settings, Network, Firewall.
2. Allow incoming connections for the terminal or Python app that runs the server.
3. Confirm both server and clients remain on the selected network.

### Linux
1. Allow TCP port `8000` in the active firewall:
   `sudo ufw allow 8000/tcp`
2. Confirm port `8000` is not blocked by a network-specific firewall.

## Test Checklist
| # | Test | Pass/Fail | Evidence |
|---|---|---|---|
| 1 | Laptop server starts at `0.0.0.0:8000` | `<blank>` | `<blank>` |
| 2 | One phone opens `/` on the laptop IP | `<blank>` | `<blank>` |
| 3 | Two or more phones connect at the same time | `<blank>` | `<blank>` |
| 4 | Private message reaches the correct recipient | `<blank>` | `<blank>` |
| 5 | Group message reaches only group members | `<blank>` | `<blank>` |
| 6 | Disconnect and reconnect restores missed messages | `<blank>` | `<blank>` |
| 7 | ACK timeout resend does not duplicate a message | `<blank>` | `<blank>` |

## Troubleshooting
| Symptom | Check | Resolution |
|---|---|---|
| Phone cannot open server URL | Laptop IP, Wi-Fi/hotspot, server binding | Verify the active IP and run on `0.0.0.0:8000` |
| Web page loads but WebSocket fails | Token, `proto`, firewall | Re-login and use `json` or `custom` |
| `UNKNOWN_PROTO` close | WebSocket URL query | Change `proto` to exactly `json` or `custom` |
| `UNAUTHORIZED` close | Token or login state | Register/login again and copy the new token |
| Messages are missing after reconnect | `last_seen_seq`, local sequence state | Send `sync` with the highest stored `seq` |
| Duplicate message appears | Local dedupe set, `msg_id` | Skip existing `msg_id`; server should ACK and not store |
| Only sender receives ACK | Routing, recipient username, active socket | Check recipient exists and is connected |
| Group member does not receive message | Membership or group ID | Verify membership in `group_members` |
| Port is unreachable | Firewall or private/public network mode | Allow TCP `8000` and reconnect to the private network |

## Results Table
| Run | Network | Laptop IP | Clients | Protocol | Private latency | Group latency | Sent bytes | Received bytes | Result |
|---|---|---|---|---|---|---|---|---|---|
| 1 | `<blank>` | `<blank>` | `<blank>` | `json` | `<blank>` | `<blank>` | `<blank>` | `<blank>` | `<blank>` |
| 2 | `<blank>` | `<blank>` | `<blank>` | `custom` | `<blank>` | `<blank>` | `<blank>` | `<blank>` | `<blank>` |
