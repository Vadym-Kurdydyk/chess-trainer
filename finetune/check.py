"""Rule-based fact check of an explanation against the facts it was written from.

It does not judge style or helpfulness; it catches the hallucinations we have actually
seen from small models: invented moves, wrong move numbers, "wins a piece" when only a
pawn is at stake, made-up mates or time trouble, and recurring patterns that aren't there.

Used twice: to filter teacher labels before training, and to score models afterwards.
"""

import re

SAN = re.compile(r"\b(O-O-O|O-O|[KQRBN][a-h]?[1-8]?x?[a-h][1-8]|[a-h]x[a-h][1-8](?:=[QRBN])?)[+#]?")
NUMBERED = re.compile(r"\b(\d{1,3})\.(\.\.)?\s?(O-O-O|O-O|[KQRBN]?[a-h]?[1-8]?x?[a-h][1-8](?:=[QRBN])?)")

PIECE_CLAIM = re.compile(
    r"\b(win|wins|winning|won|lose|loses|losing|lost|drop|drops|dropped|hang|hangs|hung|"
    r"up|down|gave away|give away|gives away|blunder(?:ed|s)?)\b[^.]{0,25}?"
    r"\b(a|the|your|his|her|their|a whole|an extra|a full)\s+(piece|knight|bishop|rook|queen|minor piece|exchange)\b",
    re.I)
MATE_WORDS = re.compile(r"\b(mate|checkmate|mating|mated)\b", re.I)
TIME_WORDS = re.compile(r"\b(low on time|time pressure|time trouble|short on time|running out of time|"
                        r"low clock|clock was low)\b", re.I)
PATTERN_WORDS = re.compile(r"\b(recurring|pattern|habit|you often|you tend|you usually|again|"
                           r"common (?:mistake|error|issue)|keeps? happening|as usual|typical (?:for you|of your))\b",
                           re.I)
SELF_CORRECTION = re.compile(r"\b(wait|or rather|i mean|correction|let me rephrase|"
                             r"since you are (?:white|black) here)\b", re.I)
EVAL_NUMBER = re.compile(r"[+-]\d+\.\d\d\b|\bcentipawn", re.I)


def _move_numbers(f: dict) -> dict[str, set[int]]:
    """SAN (without +/#) -> the move numbers it can correctly be written with."""
    played_no = int(re.match(r"(\d+)", f["move"]).group(1))
    black = f["side"] == "black"
    out: dict[str, set[int]] = {}

    def add(line: str | None, first_ply: int) -> None:
        # first_ply: 0 = the mover's move at played_no, 1 = the reply after it, ...
        for i, san in enumerate((line or "").split()):
            ply = first_ply + i + (1 if black else 0)
            out.setdefault(san.rstrip("+#"), set()).add(played_no + ply // 2)

    add(f["move"].split()[-1], 0)
    add(f.get("best_line"), 0)
    add(f.get("opponent_line"), 1)
    return out


def _material_magnitude(f: dict) -> int:
    vals = [f.get("material_after_opponent_line", 0), f.get("material_after_best_line", 0),
            f.get("material_lost_vs_best", 0)]
    return max(abs(v or 0) for v in vals)


def _piece_left_hanging(f: dict) -> bool:
    return "hung_material" in f["tags"] and any(
        not p.startswith("pawn") for p in f.get("left_hanging", []))


def check(response: str, user_prompt: str, facts: dict) -> list[str]:
    problems = []
    text = response.strip()
    if not text:
        return ["empty"]

    # 1. every SAN move mentioned must appear somewhere in the prompt's facts
    for mv in {m.group(1) for m in SAN.finditer(text)}:
        if mv not in user_prompt:
            problems.append(f"unknown_move:{mv}")

    # 2. move numbers must match where the move sits in the played move / engine lines
    valid = _move_numbers(facts)
    for m in NUMBERED.finditer(text):
        n, san = int(m.group(1)), m.group(3)
        if san in valid and n not in valid[san]:
            problems.append(f"wrong_move_number:{m.group(0)}")

    # 3. "wins/loses a piece" needs at least a minor piece of material in the facts
    if PIECE_CLAIM.search(text) and _material_magnitude(facts) < 3 and not _piece_left_hanging(facts):
        problems.append("piece_claim_without_material")

    # 4. checkmate only when the facts involve mate
    mate_in_facts = (any(t in facts["tags"] for t in ("missed_mate", "allows_mate"))
                     or facts.get("best_line_mates") or facts.get("opponent_line_mates")
                     or "checkmate" in facts.get("played", ""))
    if MATE_WORDS.search(text) and not mate_in_facts:
        problems.append("mate_without_mate")

    # 5. time trouble only when flagged
    if TIME_WORDS.search(text) and "time_pressure" not in facts["tags"]:
        problems.append("time_pressure_without_flag")

    # 6. recurring patterns only when the prompt lists one
    if "Recurring pattern: none." in user_prompt and PATTERN_WORDS.search(text):
        problems.append("pattern_without_match")

    # 7. style: no raw engine numbers, no rambling, 1-5 sentences
    if EVAL_NUMBER.search(text):
        problems.append("raw_eval_number")
    if "(" in text or SELF_CORRECTION.search(text) or len(text.split()) > 100:
        problems.append("rambling")
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
    if not 1 <= len(sentences) <= 5:
        problems.append(f"length:{len(sentences)}_sentences")
    return problems
