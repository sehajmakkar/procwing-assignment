# The brief, line by line

Each requirement, and the tests that prove it. A test checks that every name below still exists.

| The brief asks for | Proven by |
|---|---|
| 20 customers and 43 invoices are loaded | `test_the_real_invoices`, `test_the_real_invoices_load_once` |
| Placeholder addresses are replaced with a test inbox | `test_all_129_emails_are_complete_and_go_only_to_the_test_inbox`, `test_nobody_but_the_test_inbox_can_be_emailed` |
| Reminder on day 0, follow-up on day 3, final notice on day 7 | `test_the_real_playbook`, `test_steps_go_out_on_days_0_3_and_7_and_not_before`, `test_a_full_cycle_for_all_43_invoices` |
| A full cycle can run in minutes | `test_a_week_passes_in_seven_minutes`, `test_the_agent_can_be_paused_and_sped_up` |
| Each reply is matched to the right customer and invoice | `test_all_41_samples_reach_the_right_customer_and_invoice`, `test_with_only_the_sender_to_go_on_nothing_is_guessed` |
| Replies are understood | `test_the_41_samples_meet_the_target`, `test_the_new_replies_meet_the_target`, `test_every_invoice_ends_where_it_should` |
| **Promise:** date and amount recorded, chasing stops | `test_a_promise_stops_the_chasing`, `test_two_instalments_are_followed_one_by_one` |
| **Promise:** if the date passes, it goes to the workspace | `test_a_promise_is_good_until_its_day_ends_in_india` |
| **Dispute:** reason recorded, chasing stops, goes to the workspace | `test_a_customer_who_disputes_is_not_emailed_again`, `test_every_handover_shows_what_the_brief_asks_for` |
| **Says paid:** chasing stops, a person confirms the payment | `test_nothing_a_customer_writes_can_mark_an_invoice_paid`, `test_every_reply_in_every_status` |
| **Anything else:** logged, and the playbook continues | `test_every_reply_in_every_status`, `test_a_reply_without_a_commitment_is_not_called_silence` |
| **Silence:** goes to the workspace when the playbook ends | `test_silence_is_handed_over_three_days_after_the_last_email` |
| **Needs attention:** customer, invoice, amount, reason and the customer's words | `test_every_handover_shows_what_the_brief_asks_for`, `shows who, which invoice, how much, why, and what they said` |
| Says paid: received, or not received so chasing resumes | `test_a_full_payment`, `test_each_action_updates_the_list_and_the_activity`, `confirms a full payment, and removes the case` |
| Dispute: resolved so chasing resumes, or closed | `test_each_reason_offers_the_actions_the_brief_allows`, `test_each_action_updates_the_list_and_the_activity` |
| Promise passed or no reply: resume, or close with a note | `test_a_passed_promise_and_silence_can_be_resumed_or_closed`, `test_closing_without_a_note_is_refused_where_one_is_needed` |
| **All invoices:** every invoice and its status | `test_every_invoice_says_what_happens_next`, `lists every invoice with its status and what comes next` |
| **Activity:** emails, replies and status changes, each with a reason | `test_everything_is_in_the_activity_with_a_reason`, `test_the_activity_alone_explains_every_status`, `shows what happened, who did it, and why` |
| All of it together, and while things fail | `test_every_invoice_is_finished_as_the_person_decided`, `test_trouble_changes_nothing_in_the_end` |

**One deliberate difference.** The brief says anything else is logged and the playbook continues. If a customer asks us to stop emailing, gives a different contact, or writes something the agent cannot understand, it pauses and asks a person instead. The reasons are in [design.md](design.md).
