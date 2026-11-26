# Lessons carried into the API

Each rule says why it exists and which test guards it. Tests are in `tests/api/`.

## Waiting

| Rule | Why | Test |
|---|---|---|
| A wait ends at `longest_wait_seconds` (25) whatever the caller asked for | A Cloudflare tunnel ends a request at 100 seconds | `test_a_wait_with_no_news_ends_at_the_cap_not_at_what_was_asked`, `test_changes_with_nothing_new_returns_the_same_counter_at_the_cap` |
| No server-sent events: long polls only | A quick tunnel holds an event stream back until it ends, so the share link would never see an event | `test_a_wait_returns_early_when_news_arrives`, `test_changes_waits_for_the_next_change` |
| Waits run on their own thread pool, off the event loop, sized for many at once | Callers wait together (a console per device, several bots); a blocked loop would stop every other request | `test_many_requests_can_wait_at_once_and_all_hear_the_news`, `test_the_event_loop_is_free_while_requests_wait` |
| Nothing that can block runs on the event loop: the task store (a worker holds its lock while an entry is synced to disk), the scrypt hash of a new password, the devices file; a bot's browser opening waits on threads of its own (`opening_threads`) | Opening a browser takes up to 180 s and filled the default threads that sign-in, the status and the key check use; a store write or a hash on the loop stopped every other request | `test_the_event_loop_is_free_while_the_task_store_is_busy`, `test_the_event_loop_is_free_while_a_password_is_hashed`, `test_browsers_opening_never_hold_up_sign_in` |
| A wait on an unknown task is an immediate 404 | A caller must not hang on a typo | `test_a_wait_on_a_task_that_does_not_exist_is_404_at_once` |
| A wait with `steps_after` ends at the next step too; steps are counted by the store, not logged | The console's line of what the run is doing lagged a whole wait (25 s) behind each step | `test_a_wait_for_steps_returns_as_soon_as_a_step_is_on_disk`, `test_a_step_wakes_a_wait_for_steps_but_not_one_for_entries_alone` |
| A task's state and entries are read together, so `seq` is the last entry sent | A caller uses `seq` as its next `after`; a gap or repeat loses or doubles an entry | `test_a_task_carries_its_entries_after_a_number` |

## Errors

| Rule | Why | Test |
|---|---|---|
| Every error is JSON `{"error", "next"}`, including 404, 405 and a bare 500 | A dropped or HTML error becomes Cloudflare's bare 502 and tells the caller nothing | `test_every_failure_is_json_with_error_and_next`, `test_nothing_undeclared_is_served`, `test_a_wrong_method_is_a_json_405` |
| An unhandled exception is a generic 500, logged with its route's pattern, never its path | A path can hold a one-time code; a message can hold anything | `test_an_unhandled_error_is_a_json_500_with_no_details_and_is_logged`, `test_a_one_time_code_is_never_in_a_log_line` |
| An id, a box key, a seed or a site name is checked whole: `\A...\Z`, never `^...$` | `$` matches before a final newline, so `task-one\n` passed as a task id and became a folder whose name ends in a newline, a second task beside `task-one` | `test_a_bad_task_id_is_refused`, `test_a_bad_message_id_is_refused`, `test_a_bad_task_id_is_400`, `test_a_trailing_newline_is_no_key_or_seed` |
| An odd `Authorization` header is a 401, not a crash | A header with bytes outside ASCII once broke the compare | `test_an_authorization_header_with_odd_bytes_is_refused_not_a_crash`, `test_the_token_is_compared_exactly` |
| The token never appears in an error body | Errors are shown to people and pasted into chats | `test_the_token_never_appears_in_an_error` |
| `next` is a `stealthbox ...` command or null, never HTTP | A bot on the command line and a person in the console both read it; neither speaks HTTP | `test_every_next_the_api_sends_is_a_stealthbox_command_or_nothing` |

## Who may call

| Rule | Why | Test |
|---|---|---|
| Authorisation is declared per route and enforced in one function | Two if-chains of 120 and 215 lines let the rule drift | `test_the_table_is_the_documented_routes`, `test_every_route_in_the_architecture_document_is_in_the_table`, `test_each_route_lets_in_only_its_declared_callers`, `test_the_router_serves_only_what_the_table_declares` |
| A signed-in console cannot do what needs the token (links, share, smoke; handing a browser over or taking it back) | A stolen phone must not hand out links or start the tunnel; who has a browser is its bot's to change | `test_the_console_cannot_make_links`, `test_the_share_needs_the_token`, `test_the_console_cannot_change_who_has_a_browser` |
| `POST /v1/browsers/{id}/hand-over` answers the browser with `console_url`, the console at that browser from the address that works now (the share's while shared); it and `/take-back` answer the same when repeated, and a box that does not change the hold is `502` naming the command to run again | The bot sends the owner one link that opens where they are; a shell may stop the command and run it twice | `test_the_bot_hands_its_browser_over_and_takes_it_back`, `test_the_hand_over_link_goes_through_the_share_while_shared`, `test_handing_over_again_and_taking_back_what_is_not_handed_over_answer_the_same`, `test_a_box_that_does_not_change_the_hold_is_502_and_says_what_to_run` |
| `stealthbox hand-over`'s `next` tells the bot to send the owner the link, keep off the browser until they are done, then run `take-back`; a waiting task with a `url` says the browser is handed over already and that "done, carry on" takes it back; a task held by a hand-over says to run `take-back` | The bot reads `next`, not the document; told to wait for the owner to hand the browser back, it would wait for a button that does not exist | `test_hand_over_gives_the_owner_the_browser_and_the_bot_the_console_link`, `test_hand_over_while_shared_gives_a_link_that_works_anywhere`, `test_take_back_makes_the_browser_the_bots_again`, `test_waiting_for_the_owner_with_a_local_link`, `test_a_question_for_the_owner_hands_the_browser_over_and_done_carry_on_takes_it_back`, `test_a_task_held_by_a_hand_over_says_to_take_the_browser_back` |
| Whether to say the browser is handed over is read from the browser's real `held` (`task.browser_held`), never from `waiting.url` or `paused` alone: a waiting task whose browser the bot took back says to run `hand-over` first; a task paused through the API says so and not to take anything back; a run the box would not hand over or give back says which command mends it | The bot may take the browser back after the 409 told it to, and the owner would get a view-only console; `take-back` would resume a run paused on purpose; the old advice for a broken browser contradicted these failures' own text | `test_a_task_says_whether_its_browser_is_handed_over_now`, `test_a_question_for_the_owner_after_the_bot_took_the_browser_back_says_to_hand_it_over_first`, `test_a_task_paused_through_the_api_is_not_blamed_on_a_hand_over`, `test_a_run_the_box_would_not_hand_over_or_give_back_says_which_command_mends_it`, `test_the_document_says_who_hands_a_browser_over_and_that_a_held_one_stays_open` |
| The status may be read by a console device | It holds no secret, and Settings shows what is set up and the share's address | `test_a_console_device_may_read_the_status_which_holds_no_secret` |
| A task is refused with 412, and nothing is logged, while the model key is not set | Only the owner can fix it, and the client must exit 4 so the bot goes back to the owner; a half-made task would be run later with no key | `test_a_new_task_without_a_model_key_is_412_and_writes_nothing`, `test_a_message_without_a_model_key_is_412_and_adds_no_entry` |
| Sharing with no console password starts the share and answers a one-time link through it to choose one | The owner is usually away from the computer, and with no password there is no way in through the share | `test_sharing_without_a_console_password_gives_a_link_through_the_share_to_choose_one` |
| The console may start a task as the user; the token starts it as the caller | The console's message box and a bot's `chat` are the same call | `test_a_device_may_create_a_task_and_is_the_user`, `test_the_token_creates_tasks_as_the_caller` |
| A POST, or a WebSocket, with a foreign `Origin` is refused, whatever it carries | Browsers send `Origin` on every POST and socket; a page on another site must not borrow a cookie | `test_a_post_from_another_website_is_refused_whatever_it_carries`, `test_a_socket_from_another_website_is_refused_even_with_the_cookie`, `test_a_sign_in_form_from_another_website_is_refused`, `test_a_link_form_from_another_website_is_refused_and_the_link_survives`, `test_the_origin_rule` |
| A request with no `Origin` passes | A navigation, or not a browser at all | `test_a_get_with_a_foreign_origin_is_a_navigation_and_still_needs_its_cookie` |
| Pages say `Referrer-Policy: same-origin`, not `no-referrer` | With no referrer a form posts `Origin: null`, which the rule above refuses | `test_the_pages_cannot_be_framed_or_cached`, `test_the_origin_rule` |
| Nothing is cached; nothing is framed | The share goes through Cloudflare's CDN | `test_everything_is_marked_private_and_unframeable` |
| A Host header proves nothing: no sign-in is waived for `localhost`, and no password means no way in | A forged `Host: localhost` must not open the console | `test_with_no_password_there_is_no_way_in_even_with_a_forged_localhost` |

## The console password, devices, and the lockout

| Rule | Why | Test |
|---|---|---|
| scrypt (n = `password_scrypt_n`, r = 8, p = 1), only the hash kept, mode 0600; each hash records its own cost | A leaked file must not give the password, and a cost change must not break old hashes | `test_the_password_is_kept_only_as_a_private_scrypt_hash` |
| 5 wrong tries lock that visitor for 15 minutes; a locked visitor is refused before the password is looked at | Guessing must be slow, and a lock that the right password lifts is no lock | `test_five_wrong_tries_lock_that_visitor_for_fifteen_minutes` |
| One visitor's guesses lock only that visitor | A share address is public (certificate logs list it); a stranger must not lock the owner out | `test_a_strangers_guesses_lock_out_only_the_stranger` |
| The visitor is the address Cloudflare saw (`Cf-Connecting-Ip`) on a share, else the socket's | Through a tunnel every connection comes from the tunnel | `test_a_strangers_guesses_lock_out_only_the_stranger` |
| 30 wrong tries from everyone within 15 minutes lock everyone | Bounds guessing from many addresses | `test_thirty_wrong_tries_from_everywhere_lock_everyone_for_fifteen_minutes`, `test_wrong_tries_older_than_the_lockout_do_not_add_up_across_everyone` |
| A right password clears that visitor's count; a new password lifts every lock | The owner is not punished for typos, and a reset is the way out of a lock | `test_a_right_password_clears_that_visitors_count`, `test_a_new_password_lifts_every_lock` |
| Changing the password needs the current one, and that check counts toward the lockout | A stolen signed-in phone must not be able to guess the password through the change form | `test_changing_the_password_needs_the_current_one_and_a_strong_new_one`, `test_the_current_password_check_counts_toward_the_lockout` |
| Strength: at least 8 characters, 5 distinct characters, none of the guessable words, at least 50 bits ("Fair"); the page's meter is the same rule | Two copies of a rule drift | `test_password_strength`, `test_the_password_page_scores_passwords_exactly_as_the_server_does` |
| A device cookie works only on the Host it was made for, for 30 days | A cookie carried to another address (a lookalike, an old share) must not work there | `test_a_device_cookie_works_only_on_the_host_it_was_made_for`, `test_a_device_lasts_thirty_days_and_then_is_signed_out` |
| Only a hash of each cookie is kept | A copy of the devices file must sign nobody in | `test_devices_outlive_a_restart_and_the_cookie_is_never_stored` |
| The cookie is `HttpOnly; SameSite=Lax` | Lax, not Strict: a link opened from Messages is a cross-site navigation, and Strict would leave the cookie off it | `test_the_right_password_signs_in_with_a_cookie_that_lasts_thirty_days` |
| The cookie is `Secure` through a share, behind an `X-Forwarded-Proto: https` proxy, and on the owner's https address | A tunnel's proxy hands the API plain http | `test_the_cookie_is_secure_when_the_browser_came_over_https`, `test_the_cookie_is_secure_on_the_owners_https_address` |
| A new password signs every device out (this browser gets a fresh cookie) | A reset is how a lost phone is cut off | `test_a_new_password_signs_every_device_out_and_this_one_gets_a_fresh_cookie` |
| Stopping the share signs out the devices that came through it | Its address never comes back, so those cookies are of no use | `test_stopping_the_share_ends_the_process_and_signs_out_the_devices_that_came_through_it` |

## One-time links

| Rule | Why | Test |
|---|---|---|
| A link is good for `link_seconds` (15 minutes) | A link in a chat should not work next week | `test_a_link_expires_after_fifteen_minutes_with_a_page_that_says_so` |
| A link works once, even when requests race for it | Two taps, or a retry, must not save twice | `test_requests_racing_over_http_for_one_link_get_one_winner`, `test_threads_racing_for_one_link_get_one_winner`, `test_a_link_works_once` |
| A form that fails (bad key, weak password, blank field) does not use the link up | The person fixes the typo on the same page | `test_a_key_openrouter_refuses_is_not_saved_and_the_link_still_works`, `test_a_password_link_refuses_a_weak_or_mismatched_password_and_stays_good` |
| A new password voids every outstanding link | A stale reset link must not set the password again | `test_a_new_password_signs_every_device_out_and_voids_every_outstanding_link` |
| The key is checked with OpenRouter before it is saved, and saved 0600 | A mistyped key should not be kept, and a key is a secret | `test_a_good_key_is_checked_saved_privately_and_the_page_says_the_tab_can_close`, `test_a_key_openrouter_refuses_is_not_saved_and_the_link_still_works` |
| The real key check is tested against a stand-in for OpenRouter: a refusal, an error, no answer in time and no connection are each a rejection the page shows | The API tests stood a fake in for it, and an OpenRouter that took the connection and never answered raised a bare `TimeoutError` (a 500) | `test_a_key_openrouter_knows_passes_and_is_sent_as_the_bearer`, `test_a_refusal_says_what_to_tell_the_person`, `test_openrouter_out_of_reach_or_too_slow_is_a_rejection_not_a_crash` |
| The key page opens only on this computer, the share's address, or the owner's address | Another website that points its own name at this computer must not be able to swap in a key of its own | `test_the_key_page_opens_only_on_this_computer_or_through_the_links_own_address`, `test_the_key_page_opens_on_the_owners_address` |
| The password page works through the share | The person setting it is usually away from the computer | `test_the_password_page_opens_through_a_share` |
| Pages escape every value | A message is page text, not markup | `test_the_sign_in_page_after_a_wrong_password_says_so_and_escapes` |
| Pages tell the person they can close the tab, and never to press a console button that no longer exists | The person is the one reading; the console has no "Done, carry on" any more | `test_a_good_key_is_checked_saved_privately_and_the_page_says_the_tab_can_close` |
| Links start from the owner's address, else the share, else this computer | A run must never fail for lack of a share, and a link must open from where the person is | `test_links_start_from_the_owners_address_else_the_share_else_this_computer`, `test_links_are_made_from_the_owners_address_else_the_share_else_this_computer` |
| A link on this computer names the API's port as compose publishes it (`STEALTHBOX_HOST_API_PORT`, from `STEALTHBOX_API_PORT`), not the box's own 8423 | First run in a container (2026-11-21) with the port moved to 19423: `start`, `status`, `key` and `password` all printed links on 8423, which opened nothing, or another Stealthbox's console | `test_links_on_this_computer_use_the_port_compose_publishes`, `test_only_loopback_ports_are_published` |
| A question for the user links to the console from the address that works when the task is read; the log keeps the one it had | A question asked before `stealthbox share` linked to 127.0.0.1 forever, so the bot's "share, then read the task again" gave the same dead link | `test_a_question_for_the_owner_links_from_where_the_owner_is_now`, `test_waiting_for_the_owner_with_a_link_that_works_anywhere` |
| Paths given to callers are on the host: the data folder as `STEALTHBOX_HOST_DATA` names it (Windows paths for a Windows host), else the folder itself | Inside the box the data folder is `/data`, which means nothing to a bot | `test_paths_are_given_as_the_host_sees_the_data_folder`, `test_a_windows_hosts_data_folder_gives_windows_paths` |
| A path given to a caller (a task's files folder, a smoke screenshot), the folders above it and what is in it belong to the data folder's owner: handed over when written (a run's end, a smoke screenshot), only when the box runs as root with a data folder someone else owns, never through a symlink; a change the system refuses is a `note` on the task and the run ends as it did | On a Linux host the box writes as root into a folder mounted from the owner's home: `smoke/<run>/` and `tasks/` were root's and 0700, and the owner could not open the screenshot `stealthbox smoke` named (first run in a container, 2026-11-21). Docker Desktop and OrbStack map the owner already, so the Mac suites could not see it. Handed over on every read, a symlink in the files folder gave its target to the owner, and on a mount that refuses the change every read of a task was a 500 | `test_what_a_caller_opens_is_handed_to_the_data_folders_owner_and_nothing_else`, `test_a_symlink_in_what_is_handed_over_is_never_followed`, `test_a_files_folder_that_is_a_symlink_hands_over_nothing_inside_it`, `test_a_change_the_system_refuses_is_said_and_not_raised`, `test_nothing_is_handed_over_unless_the_box_runs_as_root`, `test_a_runs_files_are_handed_to_the_data_folders_owner_when_it_ends`, `test_files_the_system_will_not_hand_over_are_a_note_and_the_run_ends_as_it_did`, `test_a_screenshot_is_handed_to_the_data_folders_owner_when_it_is_written`, `test_paths_are_given_as_the_host_sees_the_data_folder` (reading hands nothing over) |

## Tasks

| Rule | Why | Test |
|---|---|---|
| A create or a message repeated is 200 and runs nothing more | A caller retries freely | `test_the_same_create_again_is_200_and_runs_nothing_more`, `test_a_message_sent_twice_is_201_then_200_and_runs_once` |
| `stealthbox chat --task <id>` creates the task when it does not exist, its first message under `--message-id` when given (`PUT` takes `message_id`); with both ids the same command run again is a repeat, and every `next` that tells a bot to run `chat` gives it `--message-id <new-message-id>`; without `--message-id` the first message again is the create repeated only while that message is at work or waits on its question, and a new message once it has a result or an answer | A bot whose shell killed `chat` and ran it again started a second task: each run made up new ids. With `--message-id` ignored on a create, the same command again posted it as a follow-up and the goal ran twice; and after a failure, `next`'s "send the message again" with the same text was taken for the create repeated and ran nothing (2026-11-21). | `test_the_same_command_with_both_ids_run_three_times_starts_one_run`, `test_a_follow_up_named_with_a_message_id_is_sent_once_however_often_it_is_run`, `test_the_create_run_again_while_its_message_works_or_waits_starts_nothing`, `test_the_message_sent_again_after_a_failed_run_runs_again`, `test_a_first_message_whose_question_was_answered_sent_again_is_a_new_message`, `test_a_create_may_name_its_first_messages_id_and_that_message_again_is_a_repeat`, `test_the_getting_unstuck_command_works_in_the_bots_browser_and_is_safe_to_run_twice`, `test_every_chat_next_tells_a_bot_to_run_names_its_message` |
| The first answer wins; the second is a 409 naming who answered | The console's "Done, carry on" and a caller can both answer; two runs would be worse than one | `test_the_first_answer_wins_and_the_second_is_told_who_answered` |
| A message is from the `user` when the console sends it and the `caller` when the token does | The model must be able to tell who said what | `test_who_sent_a_message_is_the_user_for_the_console_and_the_caller_for_the_token` |
| After a restart a cut-off run is failed `interrupted`, nothing restarts, and a question stays open | Half a checkout run twice is worse than one stopped | `test_a_restart_ends_the_run_it_cut_off_and_keeps_open_questions` |
| A step the agent is still writing is left for the next read | A last line with no newline is a write in progress | `test_a_step_still_being_written_is_left_for_the_next_read` |
| One reader and writer of the steps file (`tasks.log.StepsFile`); at a start it cuts off a step a crash tore, as the task log does | The store, the loop and the handler each read a torn last line differently, and the next step written joined the torn one, so `GET /steps` failed for good | `test_a_step_torn_by_a_crash_is_cut_off_at_the_restart_and_the_next_step_reads`, `test_the_steps_on_disk_are_counted_at_a_restart` |
| Closing a waiting task withdraws its question (a cancelled result) and lets go of what it kept in the bot's browser; a browser that is not open has no viewer (404) | A closed task waited forever; a view must never open a browser | `test_closing_a_waiting_task_withdraws_its_question`, `test_a_closed_task_lets_go_of_what_its_question_kept_and_the_browser_stays`, `test_a_closed_browser_has_no_viewer`, `test_a_browser_that_is_not_open_has_no_viewer` |

## Files

| Rule | Why | Test |
|---|---|---|
| Screenshots, files and the console's own files are served only from under their folder: `..`, absolute paths, `%2F`, a NUL byte and a link that leads out are all "no such file" | The data folder holds the token, the key and every login | `test_paths_cannot_climb_out_of_the_tasks_folder`, `test_file_inside_refuses_everything_outside_the_folder`, `test_the_console_files_cannot_be_climbed_out_of` |
| A task's files download instead of opening, and carry `nosniff` | A saved web page opened on the console's address would run as part of the console | `test_a_file_is_served_as_a_download_and_may_be_in_a_folder` |
| The app page and the one-time page templates are not served as files | The app is for a signed-in device | `test_the_stylesheet_and_script_are_served_to_anyone_but_the_app_page_and_templates_are_not` |
| `/agents.md` is the file `Config.agents_document` names (`STEALTHBOX_AGENTS_DOCUMENT`), which the image copies there | The image took only `pyproject.toml` and `src`, and the API looked three folders above its installed package: a 404 in the product | `test_the_image_carries_the_document_the_api_serves_where_the_api_looks_for_it`, `test_agents_md_is_public_and_is_the_repository_document` |

## The share and the viewer

| Rule | Why | Test |
|---|---|---|
| The tunnel's address is read from cloudflared's output, never `api.trycloudflare.com` | That name is the service cloudflared asks, and appears in its error lines | `test_the_address_is_not_taken_from_cloudflareds_own_service_name` |
| A share that died on its own is not reported | Its address is dead; links must fall back | `test_a_share_that_died_on_its_own_is_not_reported` |
| One share start or stop at a time: a second start waits for the first and gets its address; the client waits for a share longer than the API's start and stop together (`share_request_seconds`) | Two starts at once ran two tunnels and `unshare` stopped one; the client's 30 s equalled cloudflared's 30 s, so a retrying bot raced itself | `test_two_starts_at_once_run_one_tunnel_and_unshare_stops_it`, `test_the_client_waits_longer_for_a_share_than_the_api_gives_cloudflared` |
| The app stops the tunnel when it closes | A child process must not outlive the API | `test_closing_the_app_stops_the_tunnel` |
| The viewer answers with the `binary` subprotocol | A browser drops a socket whose server picks none of the subprotocols it offered (noVNC offers `binary`) | `test_bytes_go_both_ways_between_the_browser_and_the_screen` |
| The screen is connected before the socket is upgraded | A dead screen is then a JSON 502, not a socket that opens and closes | `test_a_screen_that_does_not_answer_is_502`, `test_a_browser_that_is_not_open_has_no_viewer` |
| Without the upgrade the viewer answers 200, 404 or 502 and counts no watcher, and its connection to the screen reads the RFB greeting and closes | The console asks after a socket failed, to say why; a connection closed with the greeting unread is reset | `test_the_probe_of_an_open_browser_whose_screen_answers_is_200_and_keeps_no_connection`, `test_a_browser_that_is_not_open_has_no_viewer`, `test_the_probe_of_a_screen_that_does_not_answer_is_502`, `test_the_probe_of_a_screen_that_takes_the_connection_but_never_greets_is_502` |

## What the tests run

| Rule | Why | Test |
|---|---|---|
| The API tests run the real share (with a fake cloudflared program); only the pool and the smoke test, which need a browser, are fakes | A fake can have what the real one lacks: a fake store's `list()` once hid a 500 in the product | `test_two_starts_at_once_run_one_tunnel_and_unshare_stops_it` |

## For whoever starts the server

- Pass `access_log=None` to `web.run_app`: the access log would write `/link/<code>` paths.
- aiohttp's listen backlog is 128. The old server's 5 overflowed with twenty callers and reset connections; do not lower it.
- Call `TaskStore.recover()` before `create_app`.
