"""Compare final WebSocket/TCP chat delivery with a raw UDP echo probe."""
import asyncio
import csv
import json
import statistics
import sys
import time
import urllib.request
import uuid

import websockets

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
 sys.path.insert(0, str(ROOT))

from benchmarks.udp_benchmark import run_udp_trial
from protocols import json_protocol
URL=sys.argv[1] if len(sys.argv)>1 else "ws://127.0.0.1:8000/ws"; BASE="http://"+URL.split("://",1)[1].split("/",1)[0]
CLIENT_COUNTS=(2,5,10); MESSAGES=20

def register(name):
 req=urllib.request.Request(BASE+"/api/register",data=json.dumps({"username":name,"password":"metricpass"}).encode(),headers={"Content-Type":"application/json"},method="POST")
 with urllib.request.urlopen(req) as r:return json.loads(r.read())
async def _tcp_client(index):
 name=f"metric_{index}_{uuid.uuid4().hex[:8]}"; account=await asyncio.to_thread(register,name); ws=await websockets.connect(URL+"?proto=json&token="+account["token"], ping_interval=None)
 await ws.send(json_protocol.encode_client({"type":"sync","last_seen_seq":0}))
 if (await _receive_json(ws))["type"]!="sync_batch":
  await ws.close()
  raise RuntimeError("server did not complete initial sync")
 return name,ws

async def _receive_json(ws):
 while True:
  frame=json_protocol.decode_text(await ws.recv(),"server_to_client")
  if frame=="BAD_FORMAT":continue
  if frame.get("type")=="ping":
   await ws.send(json_protocol.encode_client({"type":"pong"}));continue
  return frame

async def tcp_trial(clients):
 bots=await asyncio.gather(*(_tcp_client(i) for i in range(clients))); latencies=[];started=time.perf_counter()
 async def talk(name,ws):
  for _ in range(MESSAGES):
   mid=str(uuid.uuid4());sent=time.perf_counter();await ws.send(json_protocol.encode_client({"type":"msg","msg_id":mid,"recipient":name,"payload":"tcp metric probe"}))
   while True:
    frame=await asyncio.wait_for(_receive_json(ws),3)
    if frame.get("type")=="ack" and frame.get("msg_id")==mid:latencies.append(time.perf_counter()-sent);break
 await asyncio.gather(*(talk(name,ws) for name,ws in bots));elapsed=time.perf_counter()-started
 for _,ws in bots:await ws.close()
 ordered=sorted(latencies);total=clients*MESSAGES
 return {"transport":"tcp","clients":clients,"sent":total,"received":len(latencies),"loss_pct":round((total-len(latencies))*100/total,2),"avg_latency_ms":round(statistics.mean(latencies)*1000,3),"p95_latency_ms":round(ordered[max(0,int(len(ordered)*.95)-1)]*1000,3),"throughput_msg_s":round(len(latencies)/max(elapsed,.001),2)}
async def main():
 rows=[]
 for clients in CLIENT_COUNTS: rows.extend([await tcp_trial(clients),await run_udp_trial(clients=clients,messages=MESSAGES)])
 with open("tcp_udp_results.csv","w",newline="") as stream:
  writer=csv.DictWriter(stream,fieldnames=rows[0].keys());writer.writeheader();writer.writerows(rows)
 for row in rows:print(row)
 print("Saved tcp_udp_results.csv")
if __name__=="__main__":asyncio.run(main())
