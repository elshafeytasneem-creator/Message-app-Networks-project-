"""Member 3 benchmark for the final JSON and C1 application protocols."""
import asyncio
import csv
import json
import statistics
import sys
import time
import timeit
import urllib.request
import uuid
from pathlib import Path

import websockets

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from protocols import custom_protocol, json_protocol

URL=sys.argv[1] if len(sys.argv)>1 else "ws://127.0.0.1:8000/ws"
CLIENT_COUNTS=[2,5,10,25,50]; MSGS_PER_CLIENT=20; PASSWORD="benchpass"
PROTOCOLS = {"json": json_protocol, "custom": custom_protocol}

def register(name):
    request=urllib.request.Request("http://"+URL.split("://",1)[1].split("/",1)[0]+"/api/register",data=json.dumps({"username":name,"password":PASSWORD}).encode(),headers={"Content-Type":"application/json"},method="POST")
    with urllib.request.urlopen(request) as response:return json.loads(response.read())

def micro_benchmark():
    sample={"type":"msg","msg_id":str(uuid.uuid4()),"recipient":"alice","payload":"benchmark message"}; rows=[]
    for name,codec in PROTOCOLS.items():
        frame=codec.encode_client(sample); secs=timeit.timeit(lambda: codec.decode_text(codec.encode_client(sample), "client_to_server"),number=20000)/20000
        rows.append({"protocol":name,"frame_bytes":len(frame.encode()),"encode_decode_us":round(secs*1e6,1)})
    return rows

async def receive_server(ws, codec):
    while True:
        message = codec.decode_text(await ws.recv(), "server_to_client")
        if message == "BAD_FORMAT":
            continue
        if message.get("type") == "ping":
            await ws.send(codec.encode_client({"type": "pong"}))
            continue
        if message.get("type") == "directory_changed": continue
        return message

async def connect_bot(i,proto):
    name=f"bot_{proto}_{i}_{uuid.uuid4().hex[:6]}"; account=await asyncio.to_thread(register,name)
    ws=await websockets.connect(f"{URL}?proto={proto}&token={account['token']}")
    codec=PROTOCOLS[proto]
    await ws.send(codec.encode_client({"type":"sync","last_seen_seq":0}))
    if (await receive_server(ws, codec)).get("type") != "sync_batch":
        await ws.close()
        raise RuntimeError("server did not complete initial sync")
    return name,ws,PROTOCOLS[proto]

async def run_trial(n,proto):
    bots=await asyncio.gather(*(connect_bot(i,proto) for i in range(n))); sent_at={}; latencies=[]; received=set(); expected=n*MSGS_PER_CLIENT; done=asyncio.Event()
    async def listen(name,ws,codec):
        async for raw in ws:
            try:m=codec.decode_text(raw, "server_to_client")
            except Exception:continue
            if m == "BAD_FORMAT":continue
            if m.get("type") == "ping":
                await ws.send(codec.encode_client({"type":"pong"})); continue
            if m.get("type") in {"msg","group_msg"} and m.get("sender")!=name and m.get("msg_id") in sent_at:
                if m["msg_id"] in received: continue
                received.add(m["msg_id"])
                latencies.append(time.perf_counter()-sent_at[m["msg_id"]])
                if len(latencies)>=expected:done.set()
    async def talk(i,name,ws,codec):
        peer=bots[(i+1)%n][0]
        for _ in range(MSGS_PER_CLIENT):
            mid=str(uuid.uuid4()); sent_at[mid]=time.perf_counter()
            await ws.send(codec.encode_client({"type":"msg","msg_id":mid,"recipient":peer,"payload":"benchmark message"})); await asyncio.sleep(.01)
    listeners=[asyncio.create_task(listen(name,ws,codec)) for name,ws,codec in bots]; start=time.perf_counter()
    await asyncio.gather(*(talk(i,name,ws,codec) for i,(name,ws,codec) in enumerate(bots)))
    try: await asyncio.wait_for(done.wait(),15)
    except asyncio.TimeoutError: pass
    elapsed=time.perf_counter()-start
    for task in listeners: task.cancel()
    for _,ws,_ in bots: await ws.close()
    ordered=sorted(latencies)
    return {"protocol":proto,"clients":n,"delivered":f"{len(latencies)}/{expected}","avg_latency_ms":round(statistics.mean(latencies)*1000,2) if latencies else None,"p95_latency_ms":round(ordered[max(0,int(len(ordered)*.95)-1)]*1000,2) if ordered else None,"throughput_msg_s":round(len(latencies)/max(elapsed,.001),1)}

async def main():
    print("== Encode/decode micro-benchmark =="); [print(row) for row in micro_benchmark()]
    results=[]; print("\n== End-to-end latency and scalability ==")
    for proto in PROTOCOLS:
        for n in CLIENT_COUNTS:
            row=await run_trial(n,proto); print(row); results.append(row)
    with open("results.csv","w",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=results[0].keys()); writer.writeheader(); writer.writerows(results)
    print("\nSaved results.csv")

if __name__=="__main__": asyncio.run(main())
