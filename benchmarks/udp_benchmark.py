"""UDP echo probe used by the TCP-vs-UDP comparison.

UDP is deliberately measured as a transport probe, not used for chat delivery:
there is no ordering, retransmission, or duplicate protection in a raw datagram.
"""
import asyncio
import socket
import statistics
import time

class Echo(asyncio.DatagramProtocol):
    def connection_made(self, transport): self.transport = transport
    def datagram_received(self, data, addr): self.transport.sendto(data, addr)

async def run_udp_trial(clients=2, messages=20, payload=b"network-metrics-probe"):
    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(Echo, local_addr=("127.0.0.1", 0))
    addr = transport.get_extra_info("sockname")
    sockets = []
    for _ in range(clients):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setblocking(False)
        sockets.append(sock)
    sent = received = 0
    latencies = []
    trial_started = time.perf_counter()
    try:
        for i, sock in enumerate(sockets):
            for n in range(messages):
                packet = f"{i}:{n}:".encode() + payload
                started = time.perf_counter()
                sock.sendto(packet, addr)
                sent += 1
                try:
                    data = await asyncio.wait_for(loop.sock_recv(sock, 65535), 2)
                except asyncio.TimeoutError:
                    continue
                if data == packet:
                    received += 1
                    latencies.append(time.perf_counter() - started)
    finally:
        for sock in sockets: sock.close()
        transport.close()
    elapsed = time.perf_counter() - trial_started
    ordered = sorted(latencies)
    return {"transport":"udp", "clients":clients, "sent":sent, "received":received, "loss_pct":round((sent-received)*100/sent,2) if sent else 0, "avg_latency_ms":round(statistics.mean(latencies)*1000,3) if latencies else None, "p95_latency_ms":round(ordered[max(0,int(len(ordered)*.95)-1)]*1000,3) if ordered else None, "throughput_msg_s":round(received / max(elapsed, 0.001), 2)}
