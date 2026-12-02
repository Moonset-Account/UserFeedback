"""fuzzy_unseal 模块的单元测试。

覆盖：正常登记/验证、错位与未知位、最近码字不唯一但摘要消歧、
测量不足、错误测量拒绝、重新登记后旧回执迟到、消息位上限、
以及对调用方隐藏消息与测量。
"""

import dataclasses
import unittest

from fuzzy_unseal import (
    MAX_MESSAGE_BITS,
    EnrollmentRecord,
    Receipt,
    _distance_candidates,
    encode,
    enroll,
    validate_receipt,
    verify,
)

# Hamming(7,4) 生成矩阵（k=4, n=7，最小距离 3）。
HAMMING_74_G = [
    [1, 0, 0, 0, 1, 1, 0],
    [0, 1, 0, 0, 1, 0, 1],
    [0, 0, 1, 0, 0, 1, 1],
    [0, 0, 0, 1, 1, 1, 1],
]

MESSAGE = [1, 0, 1, 1]
ACCOUNT = "device-user-01"
SALT = b"\x01\x02\x03\x04"


def make_record(message=MESSAGE, measurement=None, **kwargs):
    if measurement is None:
        measurement = encode(message, HAMMING_74_G)
    defaults = dict(salt=SALT, params_version="v1", generation=1)
    defaults.update(kwargs)
    return enroll(ACCOUNT, message, measurement, HAMMING_74_G, **defaults)


class TestEncode(unittest.TestCase):
    def test_codeword_matches_matrix_product(self):
        self.assertEqual(encode([0, 0, 0, 0], HAMMING_74_G), [0] * 7)
        self.assertEqual(encode([1, 0, 0, 0], HAMMING_74_G), [1, 0, 0, 0, 1, 1, 0])
        self.assertEqual(encode([0, 0, 0, 1], HAMMING_74_G), [0, 0, 0, 1, 1, 1, 1])

    def test_helper_xor_codeword_recovers_measurement(self):
        measurement = [1, 1, 0, 1, 0, 0, 1]
        record = make_record(measurement=measurement)
        codeword = encode(MESSAGE, HAMMING_74_G)
        recovered = [h ^ c for h, c in zip(record.helper, codeword)]
        self.assertEqual(recovered, measurement)


class TestEnroll(unittest.TestCase):
    def test_record_persists_only_helper_salt_version_digest(self):
        record = make_record()
        self.assertIsInstance(record, EnrollmentRecord)
        field_names = {f.name for f in dataclasses.fields(record)}
        self.assertEqual(
            field_names,
            {
                "account",
                "generation",
                "params_version",
                "salt",
                "helper",
                "digest",
                "message_len",
                "code_len",
            },
        )
        # 记录中不得出现消息或原测量字段。
        for name in field_names:
            self.assertNotIn("message_bits", name)
            self.assertNotIn("measurement", name)
        self.assertEqual(record.salt, SALT)
        self.assertEqual(record.params_version, "v1")
        self.assertEqual(len(record.helper), 7)

    def test_message_length_limit_enforced(self):
        too_wide = [[1] * 3 for _ in range(MAX_MESSAGE_BITS + 1)]
        with self.assertRaises(ValueError):
            enroll(ACCOUNT, [0] * (MAX_MESSAGE_BITS + 1), [0] * 3, too_wide)

    def test_invalid_inputs_rejected(self):
        with self.assertRaises(ValueError):
            enroll(ACCOUNT, [1, 0], [0] * 7, HAMMING_74_G)  # 消息长度不符
        with self.assertRaises(ValueError):
            enroll(ACCOUNT, MESSAGE, [0] * 6, HAMMING_74_G)  # 测量长度不符
        with self.assertRaises(ValueError):
            enroll(ACCOUNT, MESSAGE, [0] * 7, HAMMING_74_G, salt=b"")  # 空盐
        with self.assertRaises(ValueError):
            enroll("", MESSAGE, [0] * 7, HAMMING_74_G)  # 空账户
        with self.assertRaises(ValueError):
            enroll(ACCOUNT, MESSAGE, [0] * 7, HAMMING_74_G, generation=0)


class TestVerify(unittest.TestCase):
    def test_exact_measurement_succeeds(self):
        record = make_record()
        receipt = verify(
            record,
            encode(MESSAGE, HAMMING_74_G),
            HAMMING_74_G,
            max_known_diff=0,
            min_known_bits=7,
            round_no=1,
        )
        self.assertIsNotNone(receipt)
        self.assertEqual(receipt.account, ACCOUNT)
        self.assertEqual(receipt.generation, 1)
        self.assertTrue(validate_receipt(record, receipt))

    def test_bit_errors_and_unknown_bits_within_budget(self):
        record = make_record()
        meas = encode(MESSAGE, HAMMING_74_G)
        meas[1] ^= 1  # 一个错位
        meas[4] = None  # 一个未知位
        meas[6] = None  # 又一个未知位
        receipt = verify(
            record,
            meas,
            HAMMING_74_G,
            max_known_diff=1,
            min_known_bits=5,
            round_no=2,
        )
        self.assertIsNotNone(receipt)
        self.assertTrue(validate_receipt(record, receipt))

    def test_errors_beyond_budget_rejected(self):
        record = make_record()
        meas = encode(MESSAGE, HAMMING_74_G)
        meas[0] ^= 1
        meas[1] ^= 1  # 两个错位，预算只有 1
        receipt = verify(
            record,
            meas,
            HAMMING_74_G,
            max_known_diff=1,
            min_known_bits=7,
            round_no=1,
        )
        self.assertIsNone(receipt)

    def test_measurement_of_other_message_rejected(self):
        record = make_record()
        other = encode([0, 1, 0, 1], HAMMING_74_G)
        receipt = verify(
            record,
            other,
            HAMMING_74_G,
            max_known_diff=0,
            min_known_bits=7,
            round_no=1,
        )
        self.assertIsNone(receipt)

    def test_insufficient_measurement_rejected(self):
        record = make_record()
        meas = encode(MESSAGE, HAMMING_74_G)
        meas[3] = None
        meas[4] = None
        meas[5] = None  # 只剩 4 个已知位，要求至少 5 个
        receipt = verify(
            record,
            meas,
            HAMMING_74_G,
            max_known_diff=0,
            min_known_bits=5,
            round_no=1,
        )
        self.assertIsNone(receipt)

    def test_all_unknown_measurement_rejected(self):
        record = make_record()
        receipt = verify(
            record,
            [None] * 7,
            HAMMING_74_G,
            max_known_diff=7,
            min_known_bits=1,
            round_no=1,
        )
        self.assertIsNone(receipt)

    def test_invalid_measurement_values_rejected(self):
        record = make_record()
        with self.assertRaises(ValueError):
            verify(
                record,
                [0, 1, 2, 0, 1, 0, 1],
                HAMMING_74_G,
                max_known_diff=0,
                min_known_bits=7,
                round_no=1,
            )
        with self.assertRaises(ValueError):
            verify(
                record,
                [0] * 6,
                HAMMING_74_G,
                max_known_diff=0,
                min_known_bits=6,
                round_no=1,
            )


class TestAmbiguousNearestCodeword(unittest.TestCase):
    """最近码字不唯一、但登记摘要能消歧的情形。

    m1 = 0000 -> c1 = 0000000；m2 = 1000 -> c2 = 1000110。
    测量取 c1 翻转第 0 位、并将第 4 位标为未知：
    在已知位上，c1 与 c2 与测量的差异数都是 1，最近码字不唯一；
    两个消息都通过距离判据，但只有 m1 通过摘要确认。
    """

    def setUp(self):
        self.message = [0, 0, 0, 0]
        self.record = make_record(message=self.message)
        self.meas = [1, 0, 0, 0, None, 0, 0]

    def test_two_candidates_pass_distance_check(self):
        candidates = _distance_candidates(self.record, self.meas, HAMMING_74_G, 1)
        self.assertEqual(sorted(candidates), [0, 8])  # 0000 与 1000

    def test_digest_disambiguates_and_issues_receipt(self):
        receipt = verify(
            self.record,
            self.meas,
            HAMMING_74_G,
            max_known_diff=1,
            min_known_bits=6,
            round_no=1,
        )
        self.assertIsNotNone(receipt)
        self.assertTrue(validate_receipt(self.record, receipt))


class TestReenrollmentAndStaleReceipt(unittest.TestCase):
    def test_old_receipt_rejected_after_reenrollment(self):
        # 第一代登记并签发回执。
        record_v1 = make_record(generation=1)
        old_receipt = verify(
            record_v1,
            encode(MESSAGE, HAMMING_74_G),
            HAMMING_74_G,
            max_known_diff=0,
            min_known_bits=7,
            round_no=1,
        )
        self.assertIsNotNone(old_receipt)
        self.assertTrue(validate_receipt(record_v1, old_receipt))

        # 重新登记：世代递增、换新盐与新测量。
        record_v2 = make_record(
            generation=2,
            salt=b"\x09\x08\x07\x06",
            measurement=[0, 1, 1, 0, 1, 0, 0],
        )
        self.assertNotEqual(record_v1.digest, record_v2.digest)

        # 旧回执迟到：对第二代记录判定为无效。
        self.assertFalse(validate_receipt(record_v2, old_receipt))

        # 新一轮验证签发第二代回执，旧记录同样不再认可它。
        new_receipt = verify(
            record_v2,
            [0, 1, 1, 0, 1, 0, 0],
            HAMMING_74_G,
            max_known_diff=0,
            min_known_bits=7,
            round_no=2,
        )
        self.assertIsNotNone(new_receipt)
        self.assertTrue(validate_receipt(record_v2, new_receipt))
        self.assertFalse(validate_receipt(record_v1, new_receipt))
        self.assertNotEqual(old_receipt.receipt_id, new_receipt.receipt_id)

    def test_cross_account_receipt_rejected(self):
        record_a = make_record()
        record_b = enroll(
            "device-user-02",
            MESSAGE,
            encode(MESSAGE, HAMMING_74_G),
            HAMMING_74_G,
            salt=SALT,
        )
        receipt_a = verify(
            record_a,
            encode(MESSAGE, HAMMING_74_G),
            HAMMING_74_G,
            max_known_diff=0,
            min_known_bits=7,
            round_no=1,
        )
        self.assertFalse(validate_receipt(record_b, receipt_a))


class TestCallerHiding(unittest.TestCase):
    def test_receipt_carries_no_message_or_measurement(self):
        record = make_record()
        receipt = verify(
            record,
            encode(MESSAGE, HAMMING_74_G),
            HAMMING_74_G,
            max_known_diff=0,
            min_known_bits=7,
            round_no=1,
        )
        self.assertIsInstance(receipt, Receipt)
        field_names = {f.name for f in dataclasses.fields(receipt)}
        self.assertEqual(
            field_names,
            {"account", "generation", "params_version", "round_no", "receipt_id"},
        )
        for value in dataclasses.astuple(receipt):
            self.assertNotIsInstance(value, (list, tuple))  # 不含位串数据


class TestMaxMessageBitsScale(unittest.TestCase):
    def test_fourteen_bit_message_roundtrip(self):
        k = MAX_MESSAGE_BITS
        # 单位矩阵作为生成矩阵（k=n=14），确定性样例。
        identity = [[1 if i == j else 0 for j in range(k)] for i in range(k)]
        message = [(i * 5 + 1) % 2 for i in range(k)]
        measurement = list(message)
        measurement[3] ^= 1  # 一个错位
        measurement[10] = None  # 一个未知位
        record = enroll(
            ACCOUNT,
            message,
            encode(message, identity),
            identity,
            salt=SALT,
        )
        receipt = verify(
            record,
            measurement,
            identity,
            max_known_diff=1,
            min_known_bits=13,
            round_no=1,
        )
        self.assertIsNotNone(receipt)
        self.assertTrue(validate_receipt(record, receipt))


if __name__ == "__main__":
    unittest.main()
