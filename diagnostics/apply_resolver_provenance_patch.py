from pathlib import Path

path = Path("diagnostics/resolve_sector_industry.py")
source = path.read_text(encoding="utf-8")

def replace_function(text, function_name, replacement):
    start_marker = f"def {function_name}("
    start = text.find(start_marker)
    if start < 0:
        raise RuntimeError(f"Could not find {function_name}")

    next_def = text.find("\ndef ", start + len(start_marker))
    next_section = text.find("\n# ============================================================", start + len(start_marker))

    candidates = [p for p in (next_def, next_section) if p >= 0]
    if not candidates:
        raise RuntimeError(f"Could not find end of {function_name}")

    end = min(candidates)
    return text[:start] + replacement.rstrip() + "\n\n" + text[end:].lstrip("\n")

# 1. Use the exact collector source identifier.
old = 'SOURCE_CHECKPOINT = "NSE_CHECKPOINT"'
new = 'SOURCE_CHECKPOINT = "NSE_QUOTE_EQUITY"'
if old not in source:
    raise RuntimeError("SOURCE_CHECKPOINT constant did not match")
source = source.replace(old, new, 1)

# 2. Validate the individual record timestamp.
timestamp_helper = '''def valid_nse_timestamp(value):
    if not isinstance(value, str) or not value.strip():
        return False

    try:
        parsed = datetime.fromisoformat(
            value.strip().replace("Z", "+00:00")
        )
        return (
            parsed.tzinfo is not None
            and parsed.utcoffset() is not None
        )
    except (TypeError, ValueError):
        return False


'''

marker = "def normalize_checkpoint("
if marker not in source:
    raise RuntimeError("normalize_checkpoint marker not found")
source = source.replace(marker, timestamp_helper + marker, 1)

# 3. Accept only current-format, complete, provenance-verified records.
source = replace_function(
    source,
    "normalize_checkpoint",
    '''def normalize_checkpoint(raw_checkpoint):
    if not isinstance(raw_checkpoint, dict):
        return {}

    classifications = raw_checkpoint.get("classifications")
    if not isinstance(classifications, dict):
        return {}

    normalized = {}
    rejected = 0

    for raw_symbol, raw_value in classifications.items():
        symbol = normalize_symbol(raw_symbol)

        if not symbol or not isinstance(raw_value, dict):
            rejected += 1
            continue

        record_source = normalize_text(
            raw_value.get("Classification Source", "")
        )
        retrieved_at = normalize_text(
            raw_value.get("Classification Retrieved At", "")
        )

        if record_source != "NSE_QUOTE_EQUITY":
            rejected += 1
            continue

        if not valid_nse_timestamp(retrieved_at):
            rejected += 1
            continue

        classification = normalize_classification(
            raw_value,
            "NSE_QUOTE_EQUITY"
        )

        if not classification_is_complete(classification):
            rejected += 1
            continue

        classification["Classification Source"] = record_source
        classification["Classification Retrieved At"] = retrieved_at
        classification["Classification Confidence"] = HIGH_CONFIDENCE
        classification["Diagnosis"] = "NSE_CLASSIFICATION_COMPLETE"

        normalized[symbol] = classification

    print(f"Verified complete checkpoint records: {len(normalized)}")
    print(f"Rejected checkpoint records: {rejected}")

    return normalized'''
)

# 4. Validate checkpoint-level metadata before accepting records.
source = replace_function(
    source,
    "load_checkpoint",
    '''def load_checkpoint():
    print("\\\\n============================================================")
    print("LOADING NSE CHECKPOINT")
    print("============================================================")
    print(f"File: {CHECKPOINT_FILE}")

    if not os.path.exists(CHECKPOINT_FILE):
        print("Checkpoint not found.")
        return {}

    try:
        with open(CHECKPOINT_FILE, "r", encoding="utf-8") as file:
            raw = json.load(file)
    except (OSError, json.JSONDecodeError) as error:
        print(f"WARNING: Unable to load checkpoint: {error}")
        return {}

    if not isinstance(raw, dict):
        print("Rejected checkpoint: invalid root structure.")
        return {}

    metadata = raw.get("metadata")
    if not isinstance(metadata, dict):
        print("Rejected checkpoint: metadata missing.")
        return {}

    expected_levels = [
        "Macro-Economic Sector",
        "Sector",
        "Industry",
        "Basic Industry",
    ]

    metadata_valid = (
        metadata.get("script_version") == "NSE_CLASSIFICATION_COLLECTOR_V3"
        and metadata.get("source") == "NSE_QUOTE_EQUITY"
        and metadata.get("classification_levels") == expected_levels
    )

    if not metadata_valid:
        print("Rejected checkpoint: V3 NSE provenance metadata mismatch.")
        return {}

    checkpoint = normalize_checkpoint(raw)
    print(f"Verified checkpoint records: {len(checkpoint)}")

    return checkpoint'''
)

# 5. Only verified complete NSE checkpoint records have source quality.
source = replace_function(
    source,
    "source_quality",
    '''def source_quality(classification):
    if not isinstance(classification, dict):
        return 0

    if classification.get("Classification Source") != "NSE_QUOTE_EQUITY":
        return 0

    if not valid_nse_timestamp(
        classification.get("Classification Retrieved At", "")
    ):
        return 0

    if not classification_is_complete(classification):
        return 0

    return 3'''
)

# 6. CSV is deliberately excluded from the resolution hierarchy.
source = replace_function(
    source,
    "resolve_from_sources",
    '''def resolve_from_sources(
    symbol,
    csv_classification,
    checkpoint_classification
):
    symbol = normalize_symbol(symbol)

    # CSV is reference-only and is never an authoritative candidate.
    checkpoint_result = checkpoint_classification.get(symbol)

    if not checkpoint_result:
        return empty_classification()

    result = normalize_classification(
        checkpoint_result,
        SOURCE_CHECKPOINT
    )

    if source_quality(result) == 0:
        return empty_classification()

    result["Classification Source"] = SOURCE_CHECKPOINT
    result["Classification Confidence"] = HIGH_CONFIDENCE
    result["Diagnosis"] = "NSE_CLASSIFICATION_COMPLETE"

    return result'''
)

# 7. Require verified checkpoint data before accessing Google Sheets.
old_gate = '''    if not checkpoint and not csv_classification:
        raise RuntimeError(
            "STOPPED SAFELY: No usable NSE classifications "
            "were found in either the CSV or checkpoint. "
            "Google Sheets was not accessed and no data was changed."
        )'''

new_gate = '''    if not checkpoint:
        raise RuntimeError(
            "STOPPED SAFELY: No verified complete V3 NSE checkpoint "
            "classifications were found. CSV data is reference-only. "
            "Google Sheets was not accessed and no data was changed."
        )'''

if old_gate not in source:
    raise RuntimeError("Main safety gate did not match")
source = source.replace(old_gate, new_gate, 1)

# Write only after all expected replacements have succeeded.
path.write_text(source, encoding="utf-8")
print("Resolver provenance safeguard applied.")
