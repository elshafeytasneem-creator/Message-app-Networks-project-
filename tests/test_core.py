import os
import tempfile
import unittest

from database import authentication, database, groups, message_history
from protocols import custom_protocol, json_protocol


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.NamedTemporaryFile(delete=False)
        self.temp.close()
        self.original_rounds = authentication.BCRYPT_ROUNDS
        authentication.BCRYPT_ROUNDS = 4
        database.configure(self.temp.name)
        database.init_db()
        authentication.register("alice", "pass1")
        authentication.register("bob", "pass1")

    def tearDown(self):
        database.configure(None)
        authentication.BCRYPT_ROUNDS = self.original_rounds
        for path in (self.temp.name, self.temp.name + "-wal", self.temp.name + "-shm"):
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass

    def test_both_codecs_round_trip_delimiters(self):
        message = {
            "type": "msg",
            "msg_id": "11111111-1111-4111-8111-111111111111",
            "recipient": "bob",
            "payload": "a|b=é",
        }
        self.assertEqual(
            json_protocol.decode_text(
                json_protocol.encode_client(message), "client_to_server"
            ),
            message,
        )
        self.assertEqual(
            custom_protocol.decode_text(
                custom_protocol.encode_client(message), "client_to_server"
            ),
            message,
        )

    def test_json_rejects_unknown_field(self):
        self.assertEqual(
            json_protocol.decode_text(
                '{"type":"msg","msg_id":"x","recipient":"bob","payload":"x","extra":1}',
                "client_to_server",
            ),
            "BAD_FORMAT",
        )

    def test_duplicate_is_one_row_and_sync_is_ordered(self):
        alice = database.get_user_by_username("alice")
        bob = database.get_user_by_username("bob")
        first = message_history.store_message("m1", alice.id, bob.id, None, "one")
        retry = message_history.store_message("m1", alice.id, bob.id, None, "one")
        self.assertEqual(first.seq, retry.seq)
        self.assertIsInstance(retry, database.ExistingRecord)
        message_history.store_message("m2", bob.id, alice.id, None, "two")
        self.assertEqual(
            [row.msg_id for row in message_history.get_messages_after(alice.id, 0)],
            ["m1", "m2"],
        )

    def test_group_membership_controls_history(self):
        alice = database.get_user_by_username("alice")
        bob = database.get_user_by_username("bob")
        group = groups.create_group("team", alice.id)
        groups.join_group(group.id, bob.id)
        message_history.store_message("g1", alice.id, None, group.id, "shared")
        self.assertEqual(
            [row.msg_id for row in message_history.get_group_history(group.id)],
            ["g1"],
        )
        self.assertTrue(groups.is_member(group.id, bob.id))
if __name__=="__main__":unittest.main()
