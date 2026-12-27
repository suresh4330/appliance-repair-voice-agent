-- Tomorrow's schedule by technician. "Tomorrow" is counted in Indian time.
SELECT technician, slot, customer, appliance, landmark, status, status_reason
FROM final_schedule
WHERE visit_date = (now() AT TIME ZONE 'Asia/Kolkata')::date + 1
ORDER BY technician_id, slot;
