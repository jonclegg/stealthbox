# Lessons carried into the console

Each rule says why it exists and which test guards it. Tests are in `tests/console/` and run
in Chromium against the real API (`pytest -m browser tests/console`).

Since 2026-11-26 the console shows the bots' open browsers and nothing else: the picked one
live and large, a strip of previews, Take over and Hand back, and Settings. Since 2026-11-29
the strip is a row of tabs in the console's one bar along the top, with the picked browser's
address and controls, and the live screen fills the rest edge to edge. The rules that
were only about tasks (the task list, the conversation, banners, Done, carry on, answering
first from two devices, one table of task states) went with them.

## Data

| Rule | Why | Test |
|---|---|---|
| The page reads only `GET /v1/changes` with `wait=25`, and `GET /v1/browsers` when the counter moved | A quick tunnel holds server-sent events back; polling every 3 seconds on top of events doubled the load | `test_only_the_long_polls_and_never_faster_than_they_return` |
| After a failed request the next asks with `wait=0`, and any change of the counter (up or down) reloads the list | A restart starts the counter from nothing; waiting for it to pass the old value would wait out the whole 25 seconds | `test_a_restart_keeps_the_screen_and_shows_what_is_open_after_it` |
| A failed poll keeps the page as it was and says "Reconnecting…" | A red bar or a blank page reads as a crash | `test_a_restart_keeps_the_screen_and_shows_what_is_open_after_it` |
| An error without the API's `error` field is "Stealthbox did not answer (HTTP n)" | That answer came from the tunnel, not Stealthbox (a 502 through HTTP/2 has no status text) | `explanation` in `api.js` (no test can make Cloudflare answer) |
| A 401 goes to `/console?signed-out#<browser>`, and the sign-in page says why | Landing on the sign-in page with no word of why leaves the person guessing | `test_signed_out_told_why_and_back_where_you_were`, `test_changing_the_password_signs_the_other_devices_out` |
| A preview's next picture replaces the old one only once it has loaded | Swapping `src` blanked the strip on every refresh | `test_previews_load_and_refresh` |
| An address naming a browser that is not open says it has closed, and never shows another in its place; only `/console` with no browser shows the newest | The owner follows a link to sign in or pay: another bot's browser in its place gets the sign-in or the payment | `test_an_unknown_browser_in_the_address_says_it_has_closed`, `test_a_browser_that_closes_says_so_and_never_shows_another_in_its_place` |
| A console out of sight lets go of its live view, and previews are fetched only while shown | A background tab counted as a watcher and kept the newest browser open and awake for ever | `test_a_console_out_of_sight_lets_go_of_the_live_view` |

## The live view

| Rule | Why | Test |
|---|---|---|
| noVNC asks for the `binary` subprotocol | The API answers only that one, and a browser drops a socket whose server picked none it offered | every live test |
| A socket that never opened is followed by one plain `GET /viewer/{id}`, which opens nothing | A WebSocket cannot read the HTTP status that refused it | `test_no_screen_says_so_and_shows_the_last_screenshot`, `tests/api/test_viewer.py` |
| The browser's preview sits under the view | noVNC is blank until it connects, longer through the share | `test_no_screen_says_so_and_shows_the_last_screenshot` |
| View only unless the owner holds the browser | Input while its bot drives fights the bot; the box also refuses the bot's input while the owner holds it | `test_take_over_type_and_paste_then_hand_back` |
| `scaleViewport`, and nothing that reflows the page on a tap | noVNC maps a pointer through the canvas's rectangle at event time; a tap that moves the canvas lands elsewhere | `test_pinch_zoom_and_scaling_keep_pointer_positions` |
| A touch screen types through an invisible 16px field that always holds two characters, out of the Tab order | iOS shows a keyboard only for a field it can see, zooms for under 16px, and Android keyboards report most keys only as input events; reached by Tab, it hid the strip and Tab fell to the page | `test_take_over_type_and_paste_then_hand_back`, `test_the_view_stays_in_sight_with_the_phone_keyboard_up`, `test_the_main_flow_works_with_the_keyboard_alone` |
| Keyboard and Paste keep the typing field focused on press | Taking focus first brought the hidden bars back and the tap landed on the page, not the button | `test_take_over_type_and_paste_then_hand_back` |
| The console takes the visual viewport's height while the page is not zoomed | iOS Safari does not shrink the page for its keyboard | `test_the_view_stays_in_sight_with_the_phone_keyboard_up` (Chromium only; not run on iOS) |
| Paste sets the remote clipboard and presses Ctrl+V there | The remote browser runs on Linux; noVNC alone would paste the remote clipboard's old text | `test_take_over_type_and_paste_then_hand_back`, `test_ctrl_v_on_the_view_pastes_what_this_computer_copied` |
| Keyboard and Paste sit on one row under the screen | A font wider than the Mac's pushed Paste onto a row of its own: 52 px less view with the keyboard up | `test_a_wide_font_keeps_keyboard_and_paste_on_one_row` |
| Chromium on Linux fires a real paste event for Control+V, carrying the real clipboard; on a Mac only Command does | The test put the text on the clipboard and sent the event itself only on a Mac; before, an earlier test's clipboard text arrived first | `test_ctrl_v_on_the_view_pastes_what_this_computer_copied` |
| F6 leaves the view | noVNC sends Tab to the remote page, so the keyboard could never leave it | `test_the_main_flow_works_with_the_keyboard_alone` |
| Full screen is the browser's own where an element can have it, and the console as it is where it cannot; either way the tabs and Settings step aside and the bar goes under the screen | iPhone Safari has no element full screen; on a Mac the menu bar drops over the top of a full screen and takes the clicks there | `test_full_screen_fills_the_screen_with_the_header_under_it`, `test_without_element_full_screen_the_view_covers_the_window` |
| Leaving the browser's screen ends full screen | A browser that closed left its empty view over the whole window | `test_leaving_the_browser_ends_full_screen` |
| Full screen stays through a hidden page, ends when another browser takes the screen, and ignores an Escape typed into the remote page | Switching Spaces dropped it; a newer browser took the screen unseen behind it; Escape meant for the remote page collapsed it | `test_full_screen_survives_a_hidden_page_and_ends_when_another_browser_takes_the_screen` |

## The page

| Rule | Why | Test |
|---|---|---|
| The console asks the owner nothing: no banners, no Done, carry on | The bot tells its person what to do; the console duplicating it confused who was in charge | `test_take_over_type_and_paste_then_hand_back` |
| The console's controls share one bar with the tabs, and the live screen runs edge to edge | A bar, a heading row, a frame with margins and a strip of large previews left the browser about a third of a 1000x560 window | `test_the_live_screen_gets_most_of_the_window` |
| On a short window (a phone on its side) the bar is one row with no brand or address, and Keyboard and Paste stand beside the screen | Height is what is short there: two rows of bar and a row of keys left the screen a third of a 375px-high phone | `test_a_phone_on_its_side_keeps_the_bar_to_one_short_row` |
| The blue edge while the owner holds the browser is drawn over the screen and takes no pointer | An outline was drawn under noVNC's canvas, so the edge showed only round the keys | screenshots `taken-over-*` |
| The keys bar is shown and hidden by the code that shows its buttons, not by a `:has()` rule | In CI the bar appeared a moment after the tag said "You have control", so the screen shrank under a click | `test_pinch_zoom_and_scaling_keep_pointer_positions` |
| On a phone the screen stays centred in the view, as noVNC places it | Moved to the top with a margin, a tap while pinched in reached the remote screen as a move without a press | `test_pinch_zoom_and_scaling_keep_pointer_positions` |
| Only the strip scrolls sideways | A hundred browsers or a long address must not push the page wider than the screen | `test_a_hundred_browsers_and_long_addresses_fit` |
| Confirms are in the page | `confirm()` blocks a phone and looks like an error | `test_settings_lists_devices_and_signs_one_out_after_asking` |
| The settings meter uses the server's rules and limits | A meter that says "Fair" for a password the server refuses | `test_the_settings_meter_scores_passwords_exactly_as_the_server_does` |
| Settings gives the share's address from `GET /v1/status`; the model key has its own row only because it is pasted there (since 2026-12-03), and no other "is set up" rows | On this computer the console's own address opens nowhere else; "Browser: Ready" was a row nobody needed | `test_settings_says_whether_the_key_is_set_and_gives_the_share_address`, `test_opened_by_another_name_the_share_address_is_this_one` |
| Settings is a dialog over the console, closed by its ×, Escape or a press outside; the browser behind stays picked and live | As a screen of its own it had no way back on a wide window, and dropped the browser being watched | `test_settings_opens_over_the_console_and_closes_three_ways`, `test_the_settings_address_opens_the_dialog_over_the_newest_browser` |
| The password form opens from a Change button and Cancel forgets what was typed | Three empty password fields were the first thing on the screen | `test_changing_the_password_signs_the_other_devices_out` |
