"""pywclread — Clean-room, read-only pure-Python reader for ALT WellCAD binary ``.wcl`` borehole logs."""

from .exporters import (
    export_csv,
    export_fractures_csv,
    export_las,
    export_lithology_csv,
    export_parquet,
    export_xarray,
)
from .mfc import MfcArchiveError, MfcReader
from .ole2 import Ole2FormatError, extract_ole2_stream, list_ole2_streams
from .wcl_reader import (
    WclAppTag,
    WclCurveTrack,
    WclDepthInfo,
    WclDocument,
    WclEnginTrack,
    WclFormatError,
    WclFracture,
    WclFractureTrack,
    WclFwsTrack,
    WclHeaderItem,
    WclHistoryEntry,
    WclLithoBed,
    WclLithoTrack,
    WclRgbTrack,
    read_wcl,
)

__all__ = [
    "MfcArchiveError",
    "MfcReader",
    "Ole2FormatError",
    "WclAppTag",
    "WclCurveTrack",
    "WclDepthInfo",
    "WclDocument",
    "WclEnginTrack",
    "WclFormatError",
    "WclFracture",
    "WclFractureTrack",
    "WclFwsTrack",
    "WclHeaderItem",
    "WclHistoryEntry",
    "WclLithoBed",
    "WclLithoTrack",
    "WclRgbTrack",
    "export_csv",
    "export_fractures_csv",
    "export_las",
    "export_lithology_csv",
    "export_parquet",
    "export_xarray",
    "extract_ole2_stream",
    "list_ole2_streams",
    "read_wcl",
]
__version__ = "0.2.0"
