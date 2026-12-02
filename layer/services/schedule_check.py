"""What a feeding schedule leaves out or says twice. Advice for the person keeping the schedule: nothing here
changes a schedule, and a gap is not an error (a flock with no line for its age simply has no plan to compare
with)."""
from collections import defaultdict


def feed_schedule_notes(lines):
    """``lines``: the active LayerFeedSchedule rows. Returns ``[{"text", "problem"}]``. A line for a breed beats
    one for every breed, so a breed's weeks are covered by its own lines and by the all-breeds lines; two lines
    of the same breed that share a week are the only real conflict (the layer module takes the first)."""
    by_breed = defaultdict(list)
    for line in lines:
        by_breed[line.breed_id].append(line)
    everyone = by_breed.get(None, [])
    notes = []
    for breed_id in sorted(by_breed, key=lambda b: (b is None, b or 0)):
        own = sorted(by_breed[breed_id], key=lambda l: (l.from_week, l.to_week))
        who = "All breeds" if breed_id is None else own[0].breed.name
        for first, second in zip(own, own[1:]):
            if second.from_week <= first.to_week:
                notes.append({"text": f"{who}: {first.name} (weeks {first.from_week}-{first.to_week}) and "
                                      f"{second.name} (weeks {second.from_week}-{second.to_week}) share weeks "
                                      f"{second.from_week}-{min(first.to_week, second.to_week)}; the first one is used.",
                              "problem": True})
        covered = set()
        for line in own + (everyone if breed_id is not None else []):
            covered.update(range(line.from_week, line.to_week + 1))
        low, high = min(l.from_week for l in own), max(l.to_week for l in own)
        missing = [w for w in range(low, high + 1) if w not in covered]
        while missing:                                       # the missing weeks as runs: 7-8, 12
            start = end = missing.pop(0)
            while missing and missing[0] == end + 1:
                end = missing.pop(0)
            span = f"week {start}" if start == end else f"weeks {start}-{end}"
            notes.append({"text": f"{who}: no feed is scheduled for {span}.", "problem": False})
    return notes
