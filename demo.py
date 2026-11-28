"""端到端手工演示：覆盖题面四类场景，全部使用本地合成数据。"""

import sys

sys.path.insert(0, ".")

from stripe_repair import RepairStatus, Stripe

data = [bytes((i * 7 + j) % 256 for j in range(8)) for i in range(4)]
stripe = Stripe.for_data(data)
print("健康校验:", stripe.verify())

# 场景 1：缺两片（D1 与 Q）
pieces = list(stripe.chunks)
pieces[1] = None
pieces[5] = None
broken = Stripe(pieces, stripe.gf_coefficients)
r = broken.repair()
print("两缺片:", r.status.value, r.repaired_slots, "还原正确:", broken.chunks == stripe.chunks)

# 场景 2：无缺片、P 片单处损坏
pieces = list(stripe.chunks)
pieces[4] = bytearray(pieces[4])
pieces[4][3] ^= 0x7F
pieces[4] = bytes(pieces[4])
broken = Stripe(pieces, stripe.gf_coefficients)
r = broken.repair()
print("单片坏:", r.status.value, r.repaired_slots, "还原正确:", broken.chunks == stripe.chunks)

# 场景 3：一缺片 + 提示另有未知坏片
pieces = list(stripe.chunks)
pieces[2] = None
broken = Stripe(pieces, stripe.gf_coefficients)
before = broken.chunks
r = broken.repair(suspect_additional_bad=True)
print("证据不足:", r.status.value, "原样保留:", broken.chunks == before)

# 场景 4：冲突综合征（两片在不同列损坏）
pieces = list(stripe.chunks)
pieces[0] = bytearray(pieces[0])
pieces[0][0] ^= 0x11
pieces[0] = bytes(pieces[0])
pieces[1] = bytearray(pieces[1])
pieces[1][5] ^= 0x22
pieces[1] = bytes(pieces[1])
broken = Stripe(pieces, stripe.gf_coefficients)
before = broken.chunks
r = broken.repair()
print("冲突:", r.status.value, "原样保留:", broken.chunks == before)
