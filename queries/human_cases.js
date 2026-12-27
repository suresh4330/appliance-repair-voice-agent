// Every case that was sent to a human, urgent ones first.
printjson(
  db.decision_logs
    .find(
      { sent_to_human: true },
      { _id: 0, visit_id: 1, agent: 1, action: 1, urgency: 1, reason: 1 },
    )
    .sort({ urgency: -1, visit_id: 1 })
    .toArray(),
);
