# The pool's lessons

Every rule and number the pool (`src/stealthbox/pool/`), the smoke test and the API's
assembly carry over from Stealthbox 1, with why each is there and the test that guards it.
Unit tests are in `tests/unit/` (run by `pytest`), whole-stack tests in `tests/stack/` and
browser-command tests in `tests/stack/test_box_client.py` (run with `pytest -m browser`),
and tests marked `box` in `tests/box/` (inside the built image).

## Workers

| Rule | Why | Guarded by |
|---|---|---|
| A browser's worker thread is the only one that touches its Patchright objects; others only queue work and set a run's controls | Sync Patchright belongs to the thread that started it | every stack test; `test_stop_mid_run_ends_it_cancelled`, `test_a_run_started_while_its_task_is_taken_over_starts_held_and_is_handed_back` |
| A worker that dies, or the pool's housekeeping, ends the whole process (`os._exit(1)`) so the supervisor restarts the API | 2026-11-14: a box queued runs for a day and ran none; the API still answered and the container looked healthy | `test_a_worker_that_dies_takes_the_whole_process_down`, `test_the_pools_housekeeping_dying_takes_the_whole_process_down` (both in a subprocess) |
| A bug or a broken browser in one run ends that run (`failed`, `error` or `browser`), not the worker; the task's text never carries the exception | The worker must outlive one bad run; an error message can hold anything | `test_a_broken_browser_or_a_bug_ends_the_run_and_not_the_worker` |
| The tab check before a connect has its own wait (`tabs_check_seconds`, 60), longer than an unborn tab's, a tab's answer and the closing together (`Config.check`) | Under the box client's 30 s call wait, a few slow tabs (5 s each, plus 2 and 10) cut the check off and failed the connect | `test_the_tab_check_before_a_connect_outlasts_its_own_waits` |
| A smoke test's browser key has a dot (`s_smoke.<id>`), which no task id has; the box takes it | `s_smoke-<hex>` was the key of a task named `smoke-<hex>` | `test_a_smoke_tests_browser_key_is_one_no_task_can_have_and_the_box_takes` |
| A broken browser or a bug during a smoke test's visit is that site's result ("not reached", with the reason), never the worker's end | A browser dying as the visit opened its tab raised out of the chore, and the worker took the whole API down with it | `test_a_browser_that_dies_during_a_visit_is_that_sites_failure_not_the_workers`, `test_a_bug_in_a_visit_is_that_sites_failure_and_the_next_site_is_still_visited` |
| An idle worker makes one Patchright round trip every `Config.browser_check_seconds` (3) | Sync Patchright reads the driver only during a call; an idle browser held 2.6 GB of events after a night | `test_a_task_carries_on_after_the_control_server_restarts` (the round trip is how a dropped connection is found) |
| A waiting or watched task's browser is connected again as soon as its connection drops, and at the API's start the box's browsers of waiting tasks are taken up (on the egress they run on); a browser whose connection has gone offers no screen | The box closes a task browser no client is connected to after `unattended_seconds` (300): after a control-server or API restart the person finishing a sign-in lost the browser, and the console kept being given a screen that was gone | `test_a_waiting_tasks_browser_is_connected_again_at_once_after_the_control_server_restarts`, `test_a_waiting_tasks_browser_is_connected_again_when_the_api_starts_again` |
| Patchright's `CDPSession.detach` raising `ValueError` is a round trip made, not a failure | It races its own bookkeeping when the browser drops the session first (2026-11-14) | none: not reproducible on demand |
| The pool's lock is never held across a call to a browser or the box | The API calls in on its event loop and a worker calls back from its thread; neither may wait on the other's browser | every test in `test_pool.py` (a fake browser and box take the lock from another thread on each call; the fixture fails the test if it was held) |
| A run is marked started only if its message is still open, checked and written under the store's lock; the run's controls exist before | A stop landing between the check and the start logged a run for a message that already had its result | `test_a_run_cannot_start_for_a_message_that_was_stopped_first`, `test_a_message_stopped_before_its_run_started_is_never_worked` |
| The `started` entry names the site the message names, and each step on disk is told to the store | The task's site shows from the start, and a caller waiting on the task hears each step | `test_a_run_starts_on_the_site_its_message_names_and_each_step_wakes_the_tasks_waiters` |

## Browsers, the cap and idle close

| Rule | Why | Guarded by |
|---|---|---|
| A browser per task, at most `Config.task_browsers` (3) | Each task works at once, with its own screen and input | `test_two_tasks_work_at_once_in_browsers_of_their_own`, `test_a_task_gets_a_browser_of_its_own_and_its_messages_queue_in_it` |
| At the cap a task waits; the least recently used idle task gives its browser up, and one closing is enough | Closing another would leave a place spare | `test_at_the_cap_a_task_waits_until_a_browser_closes`, `test_the_least_recently_used_idle_task_gives_its_browser_up`, `test_only_one_browser_closes_to_make_room`, `test_a_fourth_task_waits_for_a_browser_then_runs` |
| Idle means stopped, nothing queued, and nobody watching; a task waiting on the user or the caller is never idle | Stealthbox 1's idle close took browsers from tasks waiting on the owner, though its own docs said otherwise: the person finishing a sign-in lost the page | `test_a_task_waiting_on_the_user_or_the_caller_keeps_its_browser`, `test_an_idle_tasks_browser_closes_but_one_waiting_on_the_user_does_not` |
| Idle browsers close after `Config.idle_seconds` (1800), counted from the end of the last run or view | Memory; a run that took 40 minutes must not be closed the moment it ends | `test_an_idle_tasks_browser_closes_after_idle_seconds`, `test_a_run_counts_as_use_until_it_ends`, `test_a_watched_task_keeps_its_browser_until_the_view_ends_and_its_idle_time_passes` |
| A task whose browser was closed is told, in a `note` logged before its next run, that it starts in a new tab; the box's new browser is recognised by having only blank tabs | The model must not act on pages it no longer has; logged first, it is in the conversation the model is shown | `test_a_run_in_a_browser_new_since_the_last_one_is_told_it_starts_in_a_new_tab`, `test_an_idle_tasks_browser_closes_but_one_waiting_on_the_user_does_not` |
| A live view counts as a watcher until the view ends (`Pool.viewer_closed`); a view of a task with no browser opens one, and says at once when there is no room; the screen's socket is read once, and a view answered with none counts no watcher | A watched task keeps its browser; the console must not hang on a full box. A connection that dropped between reading "open" and reading the socket answered the view with no socket and left the watcher counted: the browser was never idle-closed or let rest, and was reconnected for ever. | `test_a_view_of_a_task_with_no_browser_opens_one`, `test_a_view_with_no_room_for_a_browser_is_refused_at_once`, `test_a_connection_that_drops_as_a_view_opens_leaves_no_watcher`, `test_a_view_waits_out_a_connection_that_comes_back`, `tests/api/test_viewer.py` |
| `screen` and `can_open` answer the viewer's probe without opening a browser or counting a watcher; `can_open` follows the view's own rule (a place free, being freed or an idle task's, and memory under the no-new-browser mark) | The console asks why a view failed; the answer must not change what it asks about | `test_the_screen_of_an_open_browser_is_found_without_opening_or_watching`, `test_a_view_can_open_a_browser_while_there_is_a_place_to_take`, `test_no_view_can_open_a_browser_above_the_no_new_browser_mark` |
| The box's browser is held awake (`/sessions/<key>/awake`) while it works or is watched, let rest otherwise | A resting browser's front tabs freeze; the live view would show a frozen frame | `test_a_task_finishes_with_an_answer_and_a_saved_file` (awake, then let go) |
| The Patchright connection is kept for the browser's whole life | The box closes a task browser no client is connected to after its unattended time | every stack test with two messages |
| A connection that dropped (Chrome quit with its last tab, the control server restarted) is made again on the next run; the browser and its tab are taken up, not replaced | The box's browsers outlive a control server restart | `test_a_task_carries_on_after_the_control_server_restarts` |
| At the box's own cap (503) the pool closes box browsers no task holds (left by a restart) and tries once more | The pool, not the box, decides what goes | none: needs a restart that leaves browsers open past the cap |
| Before connecting, tabs that do not answer `Network.setCacheDisabled` in 5 s, or have no URL after 2 s, are closed | Patchright's connect waits on every page: one hung renderer stalled every connection for the rest of a site-test shard | `test_a_healthy_browser_has_no_tab_to_close_and_no_idle_worker` (the healthy case only) |
| Idle service workers (no page or frame of their origin open) are stopped at each check | Patchright's debugger keeps them alive; 106 of them filled 10 GB and swap after a 274-site smoke test | `test_service_workers_are_checked_in_each_open_browser`, `test_a_healthy_browser_has_no_tab_to_close_and_no_idle_worker` |
| A clean stop closes every task browser (cookies copied back) and leaves a run it cut off without a result, so the next start reads it failed, interrupted | A restart is not the user's stop; the log must not say `cancelled` | `test_shutdown_closes_every_browser_and_stops_their_runs`, `test_a_run_cut_off_by_a_clean_stop_is_left_for_the_restart_to_end`, `test_the_assembled_api_runs_with_the_products_parts` |

## Memory

| Rule | Why | Guarded by |
|---|---|---|
| In use is the cgroup's `memory.current` less `inactive_file`, plus `memory.swap.current`, over `memory.max` | What the kernel cannot simply drop, and what it swapped out | `test_the_memory_guard_reads_the_cgroup_and_is_off_without_a_limit` |
| No new browser above `Config.memory_no_new_browser` (0.70); above `Config.memory_close_one` (0.85), or above the first while a task waits, one idle browser closes per check (`Config.pool_check_seconds`, 10) | Tabs CDP clients left open filled a laptop's RAM and swap; the kernel killed processes host-wide and Chrome hung for three hours | `test_no_new_browser_opens_above_the_no_new_browser_mark`, `test_above_the_close_one_mark_one_idle_browser_closes_each_check`, `test_between_the_marks_an_idle_browser_closes_only_while_a_task_waits` |
| With no limit (`memory.max` is `max`, or no cgroup at all) the guard is off, decided once at start and logged | Stealthbox 1 refused to start without a limit; a laptop run without Docker has none | `test_the_memory_guard_reads_the_cgroup_and_is_off_without_a_limit` |

## Cookies

| Rule | Why | Guarded by |
|---|---|---|
| Cookies a task browser set or changed are copied to the main browser when a run ends and when it closes; deleted ones are not | A sign-in made in one task is there for the next | `test_a_sign_in_made_in_one_task_is_there_in_the_next`, `test_cookies_go_from_a_task_browser_to_the_main_one` |
| A new task browser gets the main browser's live cookies when it connects (new) | Its profile is a copy of the main one's on disk, and Chrome writes cookies to disk on a timer: a sign-in a moment ago may not be in the copy | `test_a_sign_in_made_in_one_task_is_there_in_the_next` |
| A session cookie stays one when copied (no expiry set) | Setting an expiry would keep a session past its browser | none |

## Egress

| Rule | Why | Guarded by |
|---|---|---|
| A new browser opens on the egress of the first site its message names (not a file name, not an e-mail address) | Otherwise it starts on the box's egress and reopens at its first `open` | `test_the_site_a_message_names_opens_its_browser_on_that_sites_egress` |
| `open` asks the box's egress table; on another egress, cookies are copied back, the browser closes and opens again there, and the step's log line says so | The site, its bot-check vendor and the browser's timezone and WebRTC must all see one IP | none on this machine (the fake box keeps every site direct); the box's own `test_a_task_browser_keeps_its_egress` |
| `close_tab` goes through the box by the browser's key | The watchdog calls it from its own thread while Patchright is stuck, and the key is the same after an egress switch | `test_a_tab_is_closed_from_the_browsers_side` |
| At the end of a run still on the site `open` entered, the page's title, first 5000 characters, frame URLs, seconds since entering and whether a bot check showed there go to `/egress/report` with the API token; nothing runs in the frames | The table learns which way works; a challenge frame notices code evaluated in it | `test_the_egress_report_alone_carries_the_api_token_and_no_error_shows_it` (the call); the report from a run is unrun here |

## The screen

| Rule | Why | Guarded by |
|---|---|---|
| The screenshot is the X display, not CDP | Input is real X11 events; browser UI over the page (permission prompts, the restore bubble, open dropdowns) took clicks the model could not explain | `tests/box/test_surface.py` (passes in the image) |
| Cropped to the viewport from the window's real bounds: border = (width x scale - innerWidth x zoom) / 2 within [-scale, 8 scale], flush with the window's bottom | A popup with no side frame put a 4 px guess 8 px off screen and every screenshot of it failed (17.11.2026) | `test_the_crop_is_the_viewport_where_the_window_puts_it` (pinned to Stealthbox 1's numbers), `test_a_window_wider_than_its_page_and_a_frame_is_refused`, `test_a_pinch_zoomed_page_is_refused` |
| A whole-number scale is a block average (`reduce`), anything else LANCZOS; JPEG 85 | 6 ms against 95 ms at 2x (06.11.2026) | `test_a_whole_number_scale_averages_each_block_of_pixels`, `test_any_other_scale_is_resampled_and_the_same_size_is_left_alone` |
| A hidden page is brought to the front; a minimized window is restored; a window under 800x500 (`Config.window_min_width`, `window_min_height`) is maximized again | A minimized Chrome took every click and key nowhere while CDP still drew the page; another CDP client shrank a run's viewport to 300x250 for seven minutes | `test_a_minimized_window_is_brought_back_first`, `test_a_window_shrunk_below_the_minimum_is_maximized_again` (both pass in the image) |
| A hidden page brought to the front is grabbed only after a restore's wait (0.4-0.8 s) | Bringing the tab to the front restores its minimized window at once, and the display showed the page 0.05-0.3 s later: the screenshot was black, 2 runs in 5 (first run in the image, 2026-11-21) | `test_a_hidden_tab_brought_to_the_front_is_painted_before_it_is_grabbed`, `test_a_minimized_window_is_brought_back_first` |
| The page's innerWidth is read after the window is maximized again, not before | Read before, a 1920 px window measured around a 500 px page as a 710 px frame, and every such screenshot was refused (first run in the image) | `test_a_window_maximized_again_is_measured_after_it_is`, `test_a_window_shrunk_below_the_minimum_is_maximized_again` |
| Input goes to the box's `/input` for the tab in use; `cursor` is the box's real pointer | Every move starts from the real cursor | `test_input_goes_to_the_tab_and_answers_the_real_cursor`, `test_input_lands_where_it_is_aimed_and_the_cursor_is_the_real_one` (passes in the image) |

## The smoke test

| Rule | Why | Guarded by |
|---|---|---|
| Each site is entered at `https://<site>/`, a bot check on it worked by the agent for at most `Config.smoke_check_steps` (12), then screenshotted | It proves the install reaches sites the way a person would | `test_the_smoke_test_visits_each_site_and_screenshots_it` |
| It runs in a task browser of its own, which closes when it is done | It must never share a tab or a screen with a task | `test_a_borrowed_browser_does_its_chore_then_closes`, `test_the_smoke_test_visits_each_site_and_screenshots_it` |
| Every tab a visit opened is closed after it | Left open, they piled up until the browser ran out of memory | `test_the_smoke_test_visits_each_site_and_screenshots_it` (its browser closes clean) |
| A site that fails is a result with its reason, never an error of the whole test | One bad site must not hide the others | `test_a_smoke_test_runs_in_a_browser_of_its_own_and_reports_each_site` |
| No sites means the bot-check module's own list | | `test_no_sites_means_the_bot_check_modules_own` |

## Starting the API

| Rule | Why | Guarded by |
|---|---|---|
| The task store recovers before the app answers, and logs each task the restart cut off | Restarts are honest: nothing reruns by itself | `test_the_assembled_api_runs_with_the_products_parts`, `test_a_restart_ends_the_run_it_cut_off_keeps_an_open_question_and_carries_on` |
| `access_log=None` | The access log would write `/link/<code>` paths | (the assembly; `docs/lessons/api.md`) |
| The pool's status (which asks the box) is read off the event loop | A slow box must not stop every other request | `test_status_says_ready_once_the_box_is` |

## A task in the caller's tab

| Rule | Why | Guarded by |
|---|---|---|
| A task started with `tab` works in that tab of the main browser: no browser of its own is opened, the tab is left open where the run stopped, and the result says where | 2026-11-22: a bot driving the main browser asked for help; the agent did the step in its own browser and returned a URL, which could not rescue the bot's half-filled form, open dialog or place in a flow | `test_the_run_works_in_the_callers_tab_and_leaves_it_open_where_it_stopped`, `test_a_run_in_a_tab_works_there_and_says_the_tab_is_left_open_where_it_stopped` |
| It takes no place under the cap, waits on no memory mark, and is never the idle browser closed to make room or memory | It is the main browser, which the box keeps running: closing it frees nothing, and making the caller wait behind other tasks leaves it stuck | `test_a_task_in_a_tab_works_in_the_main_browser_at_once_and_takes_no_place`, `test_a_task_in_a_tab_opens_in_the_main_browser_above_the_no_new_browser_mark`, `test_an_idle_task_in_a_tab_is_never_closed_to_make_room` |
| Nothing here closes, copies, moves or tidies the main browser: no tab check before connecting, no cookie copy, no egress switch, no service workers stopped | The caller's tabs and its browser are the caller's | `test_the_main_browsers_service_workers_are_not_the_pools_to_close`, `test_a_run_in_a_tab_works_there_and_says_the_tab_is_left_open_where_it_stopped` (no `enter_site`) |
| One task works or waits in a tab at a time (`409`, naming the task) | Two agents driving one page undo each other | `test_one_task_at_a_time_works_in_a_tab`, `test_a_second_task_on_a_tab_another_works_in_is_409_and_says_which`, `test_one_run_per_tab_and_a_closed_tab_ends_the_run_saying_so` |
| A tab not open in the main browser is `404` at the create; one gone by the time the run starts, or closed during it, ends the run `failed` / `browser` saying so, and no other tab is taken or opened | A run that took another of the caller's tabs, or a new one, would work where the caller is not | `test_a_tab_the_main_browser_does_not_have_open_is_404`, `test_a_tab_gone_before_the_run_starts_ends_it_failed_saying_so`, `test_the_callers_tab_closed_mid_run_ends_it_and_no_other_tab_is_taken` |
| Its watcher watches the caller's tab and the windows it opens only | Dialogs in the caller's other tabs are the caller's; held between runs, they would be dismissed when the next run starts | `test_a_dialog_in_the_callers_window_is_answered_and_one_in_another_tab_is_left_alone` |
| One task in a tab works in the main browser at a time, whichever its tab; a second is refused (`409`), not queued | The main browser has one display, and the box brings a tab to the front and sends X input to whatever is in front: two runs would drive each other's tabs | `test_one_task_in_a_tab_works_in_the_main_browser_at_a_time` (store and stack) |
| A hung call in the caller's tab stops the page's script (`Runtime.terminateExecution`, on a socket held on the tab from the run's start) and ends the run; the tab is never closed | Closing a hung tab is how a task's own browser recovers, but the caller's tab is the caller's. Attaching a new session to a hung renderer never completes; one attached before answers (22.11.2026) | `test_a_hung_page_in_the_callers_tab_ends_the_run_and_the_tab_stays_open` |
| A dialog open in the caller's tab when the agent takes it is put to the model and answered as it says, never dismissed unasked | It may be what the caller is stuck on | `test_a_dialog_open_in_the_callers_tab_is_shown_to_the_model_and_answered_as_it_says` |
| A run that ends in a result lets go of the main browser; downloads go back to Chrome's default on connect; the tab is found from one target listing | Connected, the watcher held the caller's later dialogs, Patchright's download folder took the caller's downloads (and broke them when it went), and a session was opened on every caller tab | `test_a_run_in_a_tab_lets_go_of_the_main_browser_when_it_stops`, `test_the_help_touches_only_the_callers_tab_and_lets_go_of_the_main_browser`, `test_the_callers_tab_is_found_from_one_listing_without_asking_each_of_the_callers_tabs` |
| Once the caller's tab is closed, the tab repair stops the run instead of taking a same-site tab or a new one | A run in another tab works where the caller is not | `test_once_the_callers_tab_is_closed_no_other_tab_is_taken_and_the_run_is_told` |
| Connecting to the main browser is bounded (`main_connect_seconds`, 20); a connect cut short ends the run telling the caller to answer the JavaScript dialog open in the browser, and the worker starts a new Patchright driver | Patchright's connect waited for ever while any tab had a dialog open (a probe was still stuck after 110 s), a new CDP client can neither see nor answer a dialog already open, and the driver dies after a connect cut short | `test_a_dialog_already_open_in_the_main_browser_ends_the_help_saying_so_and_frees_the_slot` |
| A call still stuck `hung_call_grace_seconds` (20) after the caller's tab's script was stopped kills the run's Patchright driver; the run ends saying the page stopped answering, the tab stays open, and the worker starts a new driver | Stopping the script does not free a synchronous request, another renderer or a compositor hang, and a run stuck for good would hold the one-task-in-the-main-browser slot until a restart | `test_a_call_still_stuck_after_the_callers_tab_was_freed_is_cut_off`, `test_a_call_that_returns_after_its_tab_was_freed_is_not_cut_off`, `test_a_hang_stopping_the_script_cannot_free_ends_the_help_and_leaves_the_tab_open` |
| A tab run that cannot hold its tab, or whose tab is gone once connected, lets go of the main browser before it ends | Otherwise its connection, and its watcher on the caller's dialogs, stayed | `test_a_tab_run_that_cannot_hold_its_tab_lets_go_of_the_main_browser`, `test_a_tab_gone_after_connecting_lets_go_of_the_main_browser` |
