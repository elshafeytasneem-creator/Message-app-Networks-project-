import os
import sys
import tempfile
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
import authentication,database,custom_protocol,json_protocol,message_history
class CoreTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.NamedTemporaryFile(delete=False);self.temp.close();database.DB_PATH=self.temp.name;database.init_db();authentication.register("alice","pass1");authentication.register("bob","pass1")
 def tearDown(self):
  for path in (self.temp.name,self.temp.name+"-wal",self.temp.name+"-shm"):
   try:os.unlink(path)
   except FileNotFoundError:pass
 def test_both_codecs_round_trip_delimiters(self):
  message={"type":"msg","msg_id":"11111111-1111-4111-8111-111111111111","recipient":"bob","payload":"a|b=é"}
  self.assertEqual(json_protocol.decode(json_protocol.encode_client(message))["type"],"send")
  self.assertEqual(custom_protocol.decode(custom_protocol.encode_client(message))["type"],"send")
 def test_json_rejects_unknown_field(self):
  with self.assertRaises(json_protocol.ProtocolError):json_protocol.decode('{"type":"msg","msg_id":"x","recipient":"bob","payload":"x","extra":1}')
 def test_duplicate_is_one_row_and_sync_is_ordered(self):
  first=message_history.save_message("m1","alice","private","bob","one");retry=message_history.save_message("m1","alice","private","bob","one");self.assertFalse(first["_duplicate"]);self.assertTrue(retry["_duplicate"]);self.assertEqual(first["seq"],retry["seq"]);message_history.save_message("m2","bob","private","alice","two");self.assertEqual([row["msg_id"] for row in message_history.get_history("alice",0)],["m1","m2"])
 def test_group_membership_controls_history(self):
  message_history.create_or_join_group("team","alice");message_history.create_or_join_group("team","bob");message_history.save_message("g1","alice","group","team","shared");self.assertEqual(message_history.get_history("bob",0)[0]["body"],"shared");self.assertTrue(message_history.is_member("team","bob"))
if __name__=="__main__":unittest.main()
