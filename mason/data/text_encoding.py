"""Evidencia estructural limitada para UTF sin BOM; no identifica lenguaje."""


def structural_unicode_codec(raw: bytes) -> str | None:
    # Require a substantial ASCII-like sample. Short or non-Latin input remains ambiguous.
    sample = raw[:4096]
    candidates = []
    for width, codec in ((4, 'utf-32-le'), (4, 'utf-32-be'),
                         (2, 'utf-16-le'), (2, 'utf-16-be')):
        n = len(sample) // width
        if n < 16:
            continue
        groups = [sample[i * width:(i + 1) * width] for i in range(n)]
        little = codec.endswith('le')
        low = 0 if little else width - 1
        valid = sum(1 for group in groups if all(group[i] == 0 for i in range(width) if i != low)
                    and (32 <= group[low] <= 126 or group[low] in (9, 10, 13)))
        if valid * 100 >= n * 85:
            candidates.append((width, codec))
    if not candidates:
        return None
    best_width = max(width for width, _ in candidates)
    best = [codec for width, codec in candidates if width == best_width]
    return best[0] if len(best) == 1 else None
