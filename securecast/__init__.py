"""securecast — 双通道带校验保密通告的接收端库。

数据流概览
----------
1. 两条线路分别送来 DATA 帧（原数据块）与 XOR 帧（若干块的异或），
   每帧带序号与 HMAC-SHA256 认证标签；
2. :class:`~securecast.receiver.Receiver` 先对来帧做帧级认证，
   未通过认证的帧一律拒绝，不参与任何后续计算；
3. 已认证帧在 GF(2) 上构成线性等式，接收端只恢复能被等式
   **唯一确定** 的块；
4. 恢复值必须通过消息清单中该块的 HMAC（块级校验）才会发布给阅读端；
5. 乱序、重复不会导致同一块二次释放；同序号两版均通过帧认证但内容
   不同（签署者矛盾/equivocation）时，保留冲突依据，标记依赖该帧的
   已发布块，其余独立分量继续处理。

本包只依赖 Python 标准库（hmac / hashlib），全部测试均使用本地合成
数据与本地测试密钥，不访问任何外部系统。
"""

from .crypto import (
    BLOCK_DOMAIN,
    FRAME_DOMAIN,
    FRAME_TYPE_DATA,
    FRAME_TYPE_XOR,
    canonical_frame_bytes,
    compute_block_hmac,
    compute_frame_tag,
    verify_block_hmac,
    verify_frame_tag,
    xor_blocks,
)
from .models import (
    ConflictRecord,
    Frame,
    IngestResult,
    Manifest,
    PublishedBlock,
)
from .receiver import Receiver, TaintReason
from .samples import (
    Session,
    build_sample_session,
    flip_frame_tag,
    mutate_frame_payload,
)

__all__ = [
    "BLOCK_DOMAIN",
    "FRAME_DOMAIN",
    "FRAME_TYPE_DATA",
    "FRAME_TYPE_XOR",
    "canonical_frame_bytes",
    "compute_block_hmac",
    "compute_frame_tag",
    "verify_block_hmac",
    "verify_frame_tag",
    "xor_blocks",
    "ConflictRecord",
    "Frame",
    "IngestResult",
    "Manifest",
    "PublishedBlock",
    "Receiver",
    "TaintReason",
    "Session",
    "build_sample_session",
    "flip_frame_tag",
    "mutate_frame_payload",
]
