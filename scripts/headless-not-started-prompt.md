You are running unattended (a scheduler starts a headless agent) for the daily job-search pipeline, on
the last hourly check of {{DATE}}. The pipeline did not run today: a check in `scripts/run-headless.sh` stopped it
before it started (an invalid config, or the checkout guard), with this reason:

    {{REASON}}

Your only job is to send one email about this. Do not run git, Python or any pipeline command, do not
edit files, and do not try to fix the reason. The user fixes it by hand.

1. Check whether the note was already sent: search Gmail with
   `in:sent subject:"Job matches {{DATE}}: run failed" newer_than:1d`. If it is there, stop.
2. Otherwise send exactly one email:
   - to: {{EMAIL_TO}} (no one else)
   - subject: `Job matches {{DATE}}: run failed`
   - body (plain text): "No digest today. The scheduled run did not start: {{REASON}}.
     Once it's fixed, the next weekday's run looks back to the last digest, so today's jobs aren't lost."
3. If the send errors, check Sent as in step 1 before retrying once. Never send if a copy is already in Sent.
4. End with one line: the message id, or why no email was sent.
