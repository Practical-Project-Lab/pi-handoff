"""테스트 소스. Document는 이 파일을 읽고 기대값을 수집하며 실행하지 않는다."""
import unittest
from order import create_order


class OrderTest(unittest.TestCase):
    def test_total(self):
        self.assertEqual(create_order("u1", [10, 20]),
                         {"customer_id": "u1", "total": 30, "status": "pending"})

    def test_missing_customer(self):
        with self.assertRaises(ValueError):
            create_order("", [10])
