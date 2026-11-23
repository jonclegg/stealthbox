# Lessons carried into the console

Each rule says why it exists and which test guards it. Tests are in `tests/console/` and run
in Chromium against the real API (`pytest -m browser tests/console`).

The console is a list of what is open and one of them, live, for the person to use
(2026-11-23). It has no task states, banners, take-over or conversation: bots are the main
interface, and a caller hands a step to the owner in its own words.

## Data

| Rule | Why | Test |
|---|---|---|
| The list reads only `GET /v1/open`, with `seen` and a 25-second wait; nothing polls faster than its wait returns | A quick tunnel holds server-sent events back; Stealthbox 1 also polled every 3 seconds on top of its events | `test_only_the_long_poll_and_never_faster_than_it_returns` |
| The API looks at the box again every `open_check_seconds` inside a wait and answers on the first change | The box has no change feed for tabs; the console must still follow a tab opening, closing or coming forward within about a second | `test_a_tab_opening_and_closing_appears_and_disappears`, `tests/api/test_open.py` |
| A wait that ends with nothing changed redraws nothing | A redraw every wait moved rows under the pointer and took the keyboard's place | `test_the_tab_in_front_changing_by_itself_moves_the_highlight_not_the_rows` |
| The first tab of the listing is the one in front, and only the highlight follows it; the rows keep the order the list first saw them in | Chrome's `/json/list` puts the most recently active tab first, so its order changes with every switch, a click's included; a row jumping to the top under the pointer is lost | `test_the_tab_in_front_changing_by_itself_moves_the_highlight_not_the_rows`, `test_clicking_a_tab_brings_it_to_the_front_and_shows_it` |
| Choosing a tab brings it to the front (`Target.activateTarget`, a browser command), not a page attach | The main browser has one display, so the live view shows whatever is in front; attaching to a caller's page enables domains a site can see | `test_clicking_a_tab_brings_it_to_the_front_and_shows_it`, `test_a_task_in_a_callers_tab_opens_the_main_browser_with_that_tab_in_front` |
| A tab is not brought forward while a task works or waits in another tab of the main browser (409) | The box sends that task's input to the tab in front; fronting another would move its typing there | `test_a_tab_is_not_brought_forward_while_a_task_works_in_another` |
| After a failed request the next asks with `wait=0` | A restart starts the version from nothing; waiting on the old one would wait out the whole 25 seconds | `test_a_restart_mid_view_recovers_without_a_blank_screen` |
| A failed poll keeps the page as it was and says "Reconnecting…" | Stealthbox 1 showed a red bar or a blank page | `test_a_restart_mid_view_recovers_without_a_blank_screen` |
| An error without the API's `error` field is "Stealthbox did not answer (HTTP n)" | That answer came from the tunnel, not Stealthbox (a 502 through HTTP/2 has no status text) | `explanation` in `api.js` (no test can make Cloudflare answer) |
| A 401 goes to `/console?signed-out#<task>`, and the sign-in page says why | Stealthbox 1 reloaded into the sign-in page with no word of why | `test_signed_out_told_why_and_back_where_you_were`, `test_change_the_password_and_other_devices_are_signed_out` |
| A link to a task opens that task's browser; an unknown task, a closed one and a closed tab each say so in words | A caller's hand-off link is how the owner arrives, often from a phone | `test_a_link_to_a_task_signs_in_and_lands_on_that_task`, `test_a_task_that_does_not_exist_says_so`, `test_a_closed_task_says_its_browser_is_gone`, `test_a_tab_that_closed_says_so` |

## The live view

| Rule | Why | Test |
|---|---|---|
| Always the person's: no take-over, nothing view-only | The owner opens the console to do something in the browser; a step before typing was in the way | `test_typing_and_clicking_in_the_view_reach_the_screen_with_no_take_over` |
| noVNC asks for the `binary` subprotocol | The API answers only that one, and a browser drops a socket whose server picked none it offered | every live test |
| A socket that never opened is followed by one plain `GET` of the same `/viewer/...`, which opens nothing | A WebSocket cannot read the HTTP status that refused it; 503 is no browser, 502 an unreachable screen, 200 a view that would work | `test_no_main_browser_says_so_and_try_again_connects`, `test_a_task_whose_browser_cannot_open_says_so`, `test_a_screen_that_does_not_answer_says_so`, `tests/api/test_viewer.py`, `tests/api/test_open.py` |
| Full screen fills the window with CSS, and asks for the browser's own full screen only where it lets a page | An iPhone and a page in a frame refuse `requestFullscreen`; the button must work there too | `test_full_screen_fills_the_window_and_escape_or_the_button_leaves_it` |
| Esc leaves full screen and is kept from the remote page | noVNC sends every key to the remote browser, so the way out must be taken first | `test_full_screen_fills_the_window_and_escape_or_the_button_leaves_it` |
| `scaleViewport`, and nothing that reflows the page on a tap | noVNC maps a pointer through the canvas's rectangle at event time; a tap that moves the canvas lands elsewhere | `test_pinch_zoom_and_scaling_keep_pointer_positions` |
| A touch screen types through an invisible 16px field that always holds two characters | iOS shows a keyboard only for a field it can see, zooms for under 16px, and Android keyboards report most keys only as input events | `test_typing_and_clicking_in_the_view_reach_the_screen_with_no_take_over`, `test_the_view_stays_in_sight_with_the_phone_keyboard_up` |
| The console takes the visual viewport's height while the page is not zoomed | iOS Safari does not shrink the page for its keyboard | `test_the_view_stays_in_sight_with_the_phone_keyboard_up` (Chromium only; not run on iOS) |
| Paste sets the remote clipboard and presses V there, with Control already held (the person's own Control, or Command sent as Control); only the Paste button presses Control itself | The remote browser runs on Linux; noVNC alone would paste the remote clipboard's old text, and pressing and letting go of Control while the person still held it left the remote without it | `test_ctrl_v_on_the_view_pastes_what_this_computer_copied`, `test_a_clipboard_the_browser_will_not_read_is_explained` |
| On a Mac, Command is sent to the remote as Control and kept from noVNC; letting go of it, or leaving the window (⌘-Tab), lets go of Control | noVNC sends Command as Alt (as RealVNC does), so ⌘V reached Linux as Alt+Ctrl+V and pasted nothing, and ⌘C, ⌘A, ⌘X, ⌘Z did nothing (found 2026-11-23 on the owner's Mac; the old test faked the paste event on a Mac, so it never pressed ⌘V) | `test_ctrl_v_on_the_view_pastes_what_this_computer_copied` (a real ⌘V on a Mac), `test_command_works_as_control_on_a_mac` |
| What the remote copies comes back to this computer's clipboard only within 5 seconds of Ctrl or ⌘ with C or X in the view; otherwise the Copy button offers it | A page or the agent can write the remote clipboard; it must never replace what the person copied on their own computer | `test_what_the_box_copies_comes_back_to_this_computer`, `test_a_page_writing_the_remote_clipboard_does_not_overwrite_this_one` |
| The tag in the view's bar takes what the buttons leave and wraps its own words | A font wider than the Mac's (Linux's) pushed Paste onto a row of its own: 52 px less view with the keyboard up, and a tap measured before the bar settled landed elsewhere | `test_a_wide_font_keeps_the_view_buttons_on_one_row_with_the_tag` |
| The paste test presses the real shortcut: Command+V on a Mac, Control+V elsewhere | Chromium fires a real paste event, carrying the real clipboard, only for the platform's own shortcut; a faked event on a Mac hid that ⌘V never pasted | `test_ctrl_v_on_the_view_pastes_what_this_computer_copied` |
| F6 leaves the view, for the address above it | noVNC sends Tab to the remote page, so the keyboard could never leave it | `test_the_main_flow_works_with_the_keyboard_alone` |
| A dropped view tries again once by itself | A restart or the tunnel drops it; the person should not have to notice | `test_a_dropped_view_comes_back_by_itself` |

## The page

| Rule | Why | Test |
|---|---|---|
| Nothing open says so, with where agents connect | An empty grey box reads as broken | `test_nothing_open_says_so_and_the_first_tab_brings_the_browser_back` |
| A hundred tabs and long titles fit; nothing scrolls sideways | Agents open many tabs, and titles run long | `test_a_hundred_tabs_and_long_text_fit` |
| Every tap target is at least 44px on a phone | The console is used from phones through the share | `test_every_tap_target_is_at_least_44px_on_a_phone` |
| Confirms are in the page | `confirm()` blocks a phone and looks like an error | `test_settings_lists_devices_and_signs_one_out_after_asking`, `test_sign_out_everywhere_asks_then_signs_this_device_out_too` |
| The settings meter uses the server's rules and limits | A meter that says "Fair" for a password the server refuses | `test_the_settings_meter_scores_passwords_exactly_as_the_server_does` |
| Settings shows what is set up and the share's address from `GET /v1/status` | On this computer the console's own address opens nowhere else; the owner needs the share's | `test_settings_says_what_is_set_up_and_gives_the_share_address` |
