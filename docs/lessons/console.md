# Lessons carried into the console

Each rule says why it exists and which test guards it. Tests are in `tests/console/` and run
in Chromium against the real API (`pytest -m browser tests/console`).

## Data

| Rule | Why | Test |
|---|---|---|
| The list reads only `GET /v1/changes` (and `GET /v1/tasks` when the counter moved); the open task only `GET /v1/tasks/{id}` with `wait=25`, and its steps when the task counts more than it has | A quick tunnel holds server-sent events back; Stealthbox 1 also polled every 3 seconds on top of its events | `test_only_the_long_polls_and_never_faster_than_they_return` |
| The task's wait asks with `steps_after`, so it ends at the next step | The line of what the run is doing now lagged up to a whole wait (25 s) behind each step | `test_the_now_line_follows_the_run` |
| After a failed request the next asks with `wait=0`, and any change of the counter (up or down) reloads the list | A restart starts the counter from nothing; waiting for it to pass the old value would wait out the whole 25 seconds | `test_f_a_restart_mid_task_recovers_without_a_blank_screen` |
| A failed poll keeps the page as it was and says "Reconnecting…" | Stealthbox 1 showed a red bar or a blank page | `test_f_a_restart_mid_task_recovers_without_a_blank_screen`, `test_f_done_pressed_while_offline_is_sent_once_when_back` |
| A message keeps its id until it is accepted | Pressing again after a lost answer must not send it twice | `test_f_done_pressed_while_offline_is_sent_once_when_back` |
| An error without the API's `error` field is "Stealthbox did not answer (HTTP n)" | That answer came from the tunnel, not Stealthbox (a 502 through HTTP/2 has no status text) | `explanation` in `api.js` (no test can make Cloudflare answer) |
| A 401 goes to `/console?signed-out#<task>`, and the sign-in page says why | Stealthbox 1 reloaded into the sign-in page with no word of why | `test_e_signed_out_told_why_and_back_where_you_were`, `test_j_change_the_password_and_other_devices_are_signed_out` |
| A 409 on an answer looks up who answered first and says so | Two devices press Done at once | `test_i_two_devices_press_done_at_once`, `test_i_the_caller_answered_first` |

## The live view

| Rule | Why | Test |
|---|---|---|
| noVNC asks for the `binary` subprotocol | The API answers only that one, and a browser drops a socket whose server picked none it offered | every live test |
| A socket that never opened is followed by one plain `GET /viewer/{id}`, which opens nothing | A WebSocket cannot read the HTTP status that refused it; 503 is no browser, 502 an unreachable screen, 200 a view that would work | `test_no_browser_says_so_and_shows_the_last_screenshot`, `test_a_screen_that_does_not_answer_says_so`, `tests/api/test_viewer.py` |
| The latest step's screenshot sits under the view | noVNC is blank until it connects, longer through the share | `test_no_browser_says_so_and_shows_the_last_screenshot` |
| View only while the agent works; the owner's otherwise | Input while it drives fights the agent | `test_c_take_over_type_and_paste_then_hand_back` |
| `scaleViewport`, and nothing that reflows the page on a tap | noVNC maps a pointer through the canvas's rectangle at event time; a tap that moves the canvas lands elsewhere | `test_pinch_zoom_and_scaling_keep_pointer_positions` |
| A touch screen types through an invisible 16px field that always holds two characters | iOS shows a keyboard only for a field it can see, zooms for under 16px, and Android keyboards report most keys only as input events | `test_c_take_over_type_and_paste_then_hand_back`, `test_the_view_stays_in_sight_with_the_phone_keyboard_up` |
| The console takes the visual viewport's height while the page is not zoomed | iOS Safari does not shrink the page for its keyboard | `test_the_view_stays_in_sight_with_the_phone_keyboard_up` (Chromium only; not run on iOS) |
| Paste sets the remote clipboard and presses Ctrl+V there | The remote browser runs on Linux; noVNC alone would paste the remote clipboard's old text | `test_c_take_over_type_and_paste_then_hand_back`, `test_ctrl_v_on_the_view_pastes_what_this_computer_copied` |
| The tag in the view's bar takes what the buttons leave and wraps its own words | A font wider than the Mac's (Linux's) pushed Paste onto a row of its own: 52 px less view with the keyboard up, and a tap measured before the bar settled landed elsewhere | `test_a_wide_font_keeps_the_view_buttons_on_one_row_with_the_tag` |
| Chromium on Linux fires a real paste event for Control+V, carrying the real clipboard; on a Mac only Command does | The test put the text on the clipboard and sent the event itself only on a Mac; before, an earlier test's clipboard text arrived first | `test_ctrl_v_on_the_view_pastes_what_this_computer_copied` |
| F6 leaves the view | noVNC sends Tab to the remote page, so the keyboard could never leave it | `test_the_main_flow_works_with_the_keyboard_alone` |

## The page

| Rule | Why | Test |
|---|---|---|
| One table maps a task's state to its label and colour (`states.js`) | Stealthbox 1 had two vocabularies for one thing | `test_every_state_has_one_label_colour_group_and_banner` |
| Links in the banner and the conversation are real links | The save-login link was plain text to be long-pressed | `test_a_banner_link_is_a_real_link_and_a_dead_one_is_called_out` |
| A link to 127.0.0.1 seen from anywhere else is called out | With no share the save-login link is dead on a phone | `test_a_link_to_this_computer_is_called_out_when_the_console_is_elsewhere` |
| Confirms are in the page | `confirm()` blocks a phone and looks like an error | `test_closing_a_task_asks_first_and_returns_to_the_list`, `test_settings_lists_devices_and_signs_one_out_after_asking` |
| The settings meter uses the server's rules and limits | A meter that says "Fair" for a password the server refuses | `test_the_settings_meter_scores_passwords_exactly_as_the_server_does` |
| Settings shows what is set up and the share's address from `GET /v1/status` | On this computer the console's own address opens nowhere else; the owner needs the share's | `test_settings_says_what_is_set_up_and_gives_the_share_address` |
