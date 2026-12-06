"""Shared limits and defaults. Nothing here (or anywhere in Seetx) drives radio hardware."""

COVERAGE_MIN_HZ = 100_000.0
COVERAGE_MAX_HZ = 1_750_000_000.0

AUDIO_RATE = 48_000
WFM_CHANNEL_RATE = 240_000

OUTPUT_RATES = (250_000, 500_000, 1_000_000, 1_200_000, 2_000_000, 2_400_000)
DEFAULT_OUTPUT_RATE = 1_000_000

MODES = ("AM", "NFM", "WFM", "USB", "LSB", "CW", "RAW")

BANDWIDTHS = {
    "AM": (6_000, 8_330, 10_000, 12_500),
    "NFM": (12_500, 8_330, 16_000, 25_000),
    "WFM": (200_000, 150_000, 180_000),
    "USB": (2_700, 1_800, 2_400, 3_000, 4_000),
    "LSB": (2_700, 1_800, 2_400, 3_000, 4_000),
    "CW": (200, 500),
    "RAW": (48_000, 12_500, 200_000, 500_000, 1_000_000),
}

MIN_CHANNEL_RATE = 8_000
MAX_CHANNEL_RATE = 2_400_000

CONTROL_PORT = 5260
SDRPP_PORT = 5259  # default port of SDR++'s "SDR++ Server" source
