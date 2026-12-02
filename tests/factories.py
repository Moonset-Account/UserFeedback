"""测试共用构造工具（全部为本地合成数据，无网络、无外部依赖）。"""

from merkle_range import (
    ArchiveLibrary,
    CompositeKey,
    RootRegistry,
    Row,
    Verifier,
)

MAC_KEY = b"unit-test-mac-key-0123456789abcd"
OTHER_MAC_KEY = b"unit-test-mac-key-zzzzzzzzzzzzzz"


def make_row(business_key: str, row_number: int, **payload) -> Row:
    payload = payload or {"value": row_number}
    return Row(business_key, row_number, payload)


def build_setup(rows, version: int = 1, issued_at: str = "2026-12-03T00:00:00Z"):
    """返回 (档案库, 登记册, 复核方)，封存根已同步登记。"""
    library = ArchiveLibrary(MAC_KEY)
    seal = library.publish(version, rows, issued_at)
    registry = RootRegistry()
    registry.seal(seal.version, seal.root, seal.issued_at)
    verifier = Verifier(registry, MAC_KEY)
    return library, registry, verifier


def key(business_key: str, row_number: int) -> CompositeKey:
    return CompositeKey(business_key, row_number)


def fetch_all(library, verifier, version, query, page_size):
    """出证并逐页复核，返回 (页面列表, 拼接行键列表)。"""
    pages = [library.first_page(version, query, page_size)]
    verifier.verify_page(pages[0])
    while pages[-1].continuation is not None:
        token = pages[-1].continuation
        pages.append(library.next_page(version, query, page_size, token))
        verifier.verify_page(pages[-1])
    rows = verifier.stitch(pages)
    return pages, rows


def row_keys(rows):
    return [(r.key.business_key, r.key.row_number) for r in rows]
