"""500 made-up customers. The same seed always gives the same customers and the same replies."""

import random

from repair_agent.config import SLOTS

SEED = 42
CUSTOMERS = 500
TECHNICIANS = 150  # 600 places for 500 visits
WAITING = 50

# How common each conversation is, and what the customer says. The fake model knows these replies.
CONVERSATIONS = [
    (50, ["1", "The washing machine does not spin", "Near City Mall, gate 2", "KEEP"]),
    (15, ["3", "Come between 4 and 6 pm instead", "The AC is not cooling", "Opposite the post office"]),
    (10, ["2"]),
    (8, None),  # does not answer
    (5, ["1", "How much will the repair cost?", "The water purifier is leaking", "Next to Lotus Park", "KEEP"]),
    (5, ["1", "The microwave does not heat, and I live behind Central School", "Come sometime after lunch, maybe",
         "Hmm, I am not sure, it depends on my work"]),
    (3, ["7", "7", "7"]),
    (2, ["1", "There is a burning smell"]),
    (2, ["Do not call me again"]),
]
KEEP = {"09-11": "9 to 11 am please", "11-13": "11 am to 1 pm is fine",
        "14-16": "2 to 4 pm is fine", "16-18": "Come between 4 and 6 pm instead"}


def make_dataset() -> tuple[dict, dict]:
    """Returns the rows to load, and the replies of each visit (None means no answer)."""
    rng = random.Random(SEED)
    places = [(technician, slot) for technician in range(1, TECHNICIANS + 1) for slot in SLOTS]
    rng.shuffle(places)
    everyone = range(1, CUSTOMERS + WAITING + 1)
    data = {
        "technicians": [{"id": i, "name": f"Technician {i}"} for i in range(1, TECHNICIANS + 1)],
        "customers": [{"id": i, "name": f"Customer {i}", "phone": f"+91 00000 {i:05}", "language": "en"}
                      for i in everyone],
        "visits": [{"id": i, "customer_id": i, "technician_id": places[i][0], "slot": places[i][1],
                    "appliance": "washing machine"} for i in range(1, CUSTOMERS + 1)],
        "waiting_list": [{"id": i, "customer_id": CUSTOMERS + i, "position": i,
                          "accepted_slots": rng.sample(SLOTS, 2), "appliance": "refrigerator",
                          "problem": "not cooling", "landmark": "near the park"} for i in range(1, WAITING + 1)],
    }
    weights, conversations = zip(*CONVERSATIONS, strict=True)
    replies = {}
    for visit in data["visits"]:
        said = rng.choices(conversations, weights)[0]
        replies[visit["id"]] = said and [KEEP[visit["slot"]] if line == "KEEP" else line for line in said]
    return data, replies
