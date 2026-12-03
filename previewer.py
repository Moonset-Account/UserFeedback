"""顶层便捷模块：``from previewer import preview_image`` 同样可用。

实现位于 :mod:`grayscale_preview` 包，本文件只是再导出，便于把工作区根目录
直接加入 ``sys.path`` 后以 ``previewer`` 为名引用。
"""

from grayscale_preview import (  # noqa: F401
    CropOp,
    FilterOp,
    MirrorOp,
    PreviewResult,
    Rect,
    SampleOp,
    StageTrace,
    apply_op,
    build_preview,
    extract_cover_rects,
    load_spec,
    main,
    parse_chain,
    parse_operation,
    preview_image,
    process_preview,
    row_spans,
    run_spec,
)

__all__ = [
    "Rect",
    "CropOp",
    "MirrorOp",
    "FilterOp",
    "SampleOp",
    "PreviewResult",
    "StageTrace",
    "preview_image",
    "process_preview",
    "build_preview",
    "apply_op",
    "row_spans",
    "extract_cover_rects",
    "parse_operation",
    "parse_chain",
    "load_spec",
    "run_spec",
    "main",
]
