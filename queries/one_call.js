// One saved call: the transcript, the extracted JSON and the outcome.
const lastDay = db.call_records.find().sort({ visit_date: -1 }).limit(1).next().visit_date;
printjson(db.call_records.findOne({ visit_date: lastDay, visit_id: 8 }));
