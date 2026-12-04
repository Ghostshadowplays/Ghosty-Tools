"""Display helpers for measurements from speedtest-cli and saved history."""

import re


def valid_server_latency(value):
    # speedtest-cli adds 3600 seconds per failed probe, then divides the sum by six
    # before converting to milliseconds. Even one failed probe adds 600,000 ms.
    try:
        return 0 < float(value) < 600_000
    except (TypeError, ValueError):
        return False


def display_speed_test_result(result):
    """Normalize legacy Ping lines without changing the stored history."""
    lines = []
    for line in result.splitlines():
        match = re.fullmatch(r"(?:Ping|Latency):[ ]*(\S+)[ ]+ms", line)
        if match:
            value = match[1]
            line = f"Latency: {value} ms" if valid_server_latency(value) else "Latency: Unavailable"
        lines.append(line)
    return "\n".join(lines)
