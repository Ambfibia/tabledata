import json
from pathlib import Path
import tempfile
import unittest

import xdt


class AuthoringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = xdt.schema(xdt.HERE)
        cls.original = json.loads(xdt.XDT.read_bytes())

    def test_round_trip(self):
        doc = self.original
        # Separate table containers so compilation cannot mutate the reference.
        result = {k: v.copy() if isinstance(v, dict) else v for k, v in doc.items()}
        self.assertEqual([], xdt.compile_tables(xdt.HERE, result))
        self.assertEqual(xdt.dumps(doc), xdt.dumps(result))

    def test_sparse_objectives_preserve_slot_and_zero_count(self):
        spec = self.spec["mission"]
        fields = {"id": 29, "mission": 2, "type": 5, "objectives": [
            {"enemy": 7, "dropRate": 99}, {}, {"item": 3, "count": 2}]}
        row = xdt.expand(spec, fields)
        self.assertEqual(row["m_iCSUEnemyID"], [7, 0, 0])
        self.assertEqual(row["m_iCSUItemNumNeeded"], [0, 0, 2])
        self.assertEqual(row["m_iCSUNumToKill"], [0, 0, 0])
        self.assertEqual(row["m_iSTJournalIDAdd"], 29)
        self.assertEqual(xdt.compact(spec, row), fields)

    def test_optional_zero_differs_from_absent(self):
        spec = self.spec["hat"]
        regular = xdt.expand(spec, {"id": 25})
        starter = xdt.expand(spec, {"id": 25, "starterZone": 0})
        self.assertNotIn("m_iStarterZoneEnabled", regular)
        self.assertNotIn("m_iCashAble", starter)
        self.assertEqual(starter["m_iStarterZoneEnabled"], 0)
        self.assertEqual(starter["m_iItemName"], 25)
        self.assertEqual(starter["m_iEquipLoc"], 4)

    def test_profile_and_explicit_override(self):
        row = xdt.expand(self.spec["npc"], {"id": 500, "profile": "mob", "hp": 45, "runSpeed": 0})
        self.assertEqual(row["m_iTeam"], 2)
        self.assertEqual(row["m_iHP"], 45)
        self.assertEqual(row["m_iRunSpeed"], 0)

    def test_bad_rows(self):
        for name, fields in [
            ("npc", {"id": 1, "profile": "typo"}),
            ("npc", {"id": 1, "profile": "mob", "hp": True}),
            ("hat", {"id": 1, "pricee": 2}),
            ("hat", {"id": 1, "starterZone": 0, "cash": 0}),
            ("mission", {"id": 1, "mission": 1, "type": 1, "objectives": [{}] * 4}),
            ("mission", {"id": 1, "mission": 1, "type": 1, "objectives": [{"kilss": 1}]}),
        ]:
            with self.subTest(name=name, fields=fields), self.assertRaises(ValueError):
                xdt.expand(self.spec[name], fields)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "npc.jsonl"
            path.write_text('{"id":1,"profile":"mob"}\n' * 2)
            with self.assertRaisesRegex(ValueError, "duplicate id"):
                list(xdt.read_rows(path.parent, "npc", self.spec["npc"]))

    def test_new_invalid_link_is_rejected(self):
        previous = self.original["m_pMissionTable"]["m_pMissionData"]
        doc = dict(self.original, m_pMissionTable={"m_pMissionData": previous.copy()})
        doc["m_pMissionTable"]["m_pMissionData"][1] = dict(previous[1], m_iSUOutgoingTask=999999)
        with self.assertRaisesRegex(ValueError, "missing ID"):
            xdt.validate_links(doc, previous)


if __name__ == "__main__":
    unittest.main()
