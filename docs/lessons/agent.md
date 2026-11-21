# The agent's lessons

Every measured number, wait and workaround the agent carries over from Stealthbox 1, with
why it is there and the test that guards it. Dates are when the old code measured or met
it. Browser tests are in `tests/browser/`, the rest in `tests/unit/`.

## The model

| What | Why | Guarded by |
|---|---|---|
| Default model `deepseek/deepseek-v4.1-flash`, reasoning effort low | Of DeepSeek's models only the Flash line reads images; on a grounding probe it was within 5 px of a button centre where `deepseek-v4-flash-vision-exp` was 25-65 px off, at a fifth of the price. Reasoning off loses the accuracy. | `test_an_answer_with_its_cost_and_reasoning` (the request carries `reasoning: low`) |
| `provider: {"sort": "latency"}` | Load-balanced, 15 replayed steps went to seven providers, 8% of the prompt cached, 2.6 s median, 15 s worst; sorted by latency nearly all went to one, 66-85% cached (06.11.2026). | `test_an_answer_with_its_cost_and_reasoning` |
| Temperature 0.1, JSON mode | One action a step, the same way each time. | `test_an_answer_with_its_cost_and_reasoning` |
| An answer cut off at `max_tokens` (8000) is asked once more with twice the room, never again | Reasoning can use the whole budget; a 32,000-token answer takes minutes, and a dense date picker sat eight minutes on one step. | `test_an_answer_cut_off_by_its_budget_is_asked_for_once_more_with_twice_the_room`, `test_only_once` |
| An answer that is not the JSON object is asked for once more, with the bad answer sent back as the model's turn | Plain JSON mode does not bind Claude: 26 of 383 escalated steps (to 17.11.2026) came back as tool-call markup; a schema would bind it, but Anthropic refused the answer format's schema as too complex after three minutes. | `test_an_answer_that_is_not_the_json_is_asked_for_once_more`, `test_a_rejected_answer_goes_back_as_the_models_turn_with_the_ask_to_answer_again`, `test_an_answer_that_is_not_the_json_twice_is_not_acted_on` |
| Code fences and text around the object are tolerated | Models other than DeepSeek wrap the object. | `test_reading_the_json_object_out_of_an_answer` |
| 401 and 402 end the message at once, saying what to do | Asking again cannot help; it used to try three times and say "kept failing". | `test_no_credits_says_where_to_add_them`, `test_a_refused_key_says_how_to_replace_it`, `test_an_account_the_model_refuses_ends_the_message_at_once` |
| A 200 with no `choices`, or a body that is not an answer, is a model error, not a crash | A provider error came back as a 200 with an `error` object and crashed a run halfway through a purchase (17.11.2026). | `test_a_200_with_no_choices_is_an_error_not_a_crash`, `test_a_body_that_is_not_an_answer_is_an_error_not_a_crash` |
| Three model failures in a row end the message (`Config.model_failures_in_a_row`), 1.5-2.5 s apart | A provider can drop one call; a dead one should not hold a run forever. | `test_three_model_failures_in_a_row_end_the_message`, `test_a_model_failure_then_an_answer_carries_on` |
| 180 s timeout on a model call | The longest a reasoning answer is worth waiting for. | `test_a_model_that_does_not_answer_in_time_is_an_error` |
| `remember` and `note` given as the action are kept | 33 of 8,279 steps (to 17.11.2026) named one as the action, and each was lost as a wait. | `test_remember_or_note_given_as_the_action_is_kept_aside`, `test_remember_is_kept_for_the_message_and_returned_for_the_next` |
| Escalation: one stronger-model step at a time, never two in a row, at most `Config.escalation_steps` (8) a message | In 455 runs (to 17.11.2026) 348 of 372 escalated steps left the page as it was, and once a run escalated it stayed so (81 steps in a row on one, $2.94). | `test_a_stuck_step_escalates_one_at_a_time_up_to_the_limit`, `test_escalation_takes_one_step_at_a_time_and_stops_at_its_limit` |
| A cost cap a message (`Config.message_cost_limit_usd`), checked before each call, and no lessons call after it | No run had a budget; one spent $2.94 on escalated steps. | `test_the_cost_cap_ends_the_message_before_another_model_call` |
| `read`'s prompt line: trust the screenshot for a button's state | Stripe's Pay button read "Pay Processing" in the text while the screenshot showed a plain Pay button; it stopped a purchase. | `test_the_action_list_is_the_table` |
| The whole conversation with its speakers (caller, user, you, notices) | The model must tell the calling program from the person in the console, and a hand-off continues from earlier messages. | `test_the_conversation_names_each_speaker`, `test_the_conversation_is_shown_with_who_said_what` |
| After a message that hit trouble, one text-only call for lessons | The model writes notes as it goes, but under pressure it often does not. | `test_after_trouble_the_model_is_asked_for_lessons_and_they_are_kept`, `test_lessons_after_trouble_are_written_to_the_sites_they_name` |

## Progress

| What | Why | Guarded by |
|---|---|---|
| A run stops after `Config.stuck_steps` (12) screenshots in a row that match one of the two before; A, B, A, B counts | One training lesson took more than 40 steps of real progress and was cut off by a step count. | `test_steps_without_progress_count_back_from_the_current_screen`, `test_steps_that_change_nothing_end_the_message_before_another_model_call` |
| The no-progress check runs before the model call | Checked after, every such ending paid for one call it did not use. | `test_steps_that_change_nothing_end_the_message_before_another_model_call` |
| Screens compared full size, a pixel changed when it differs by more than 40 levels | A video's clock moving is a change; JPEG noise is not. | `test_a_video_clock_moving_counts_as_a_change_but_jpeg_noise_does_not` |
| 400 steps a message (`Config.step_cap`) | A guard against a page whose animation never stops. | `test_the_step_cap_ends_the_message` |
| 3 waits on an unchanged screen add a NOTE; 6 escalate (`Config.still_waits`) | A training course's video stopped itself at 0:59 on a "check yourself" card and the model waited 40 steps, "playing at 0:59". | `test_still_waits_count_waits_that_left_the_screen_as_it_was`, `test_a_video_that_stops_itself_is_noticed_and_played_on_until_next_unlocks` |
| Going round in circles: 3 identical actions, or 6 on one URL with at most 2 different ones (points on a 20 px grid), not waits or holds | Escape, click, Escape, click; read, scroll, read, scroll. | `test_three_identical_actions_on_one_page_are_circles`, `test_six_steps_of_two_actions_on_one_page_are_circles` |
| The same action on the same target (or within 12 px) on the same URL three times adds a nudge to the step log | Run 7 lost two sites to the same click 20 times over; ChatGPT's composer was clicked at three spots 200 times, so the target, not the point, is compared. | `test_the_same_action_at_the_same_place_three_times_repeats`, `test_repeats_go_by_the_target_when_it_is_known` |
| 5 steps in a row whose tab is gone end the run (`Config.dead_tabs_in_a_row`) | When even replacing the tab fails the browser is gone: a Temu run went round 400 times in 3 minutes (16.11.2026). | `test_a_browser_that_is_gone_ends_the_run` |

## The page

| What | Why | Guarded by |
|---|---|---|
| One scan script per frame in view; frames only an out-of-view iframe can hold are never asked for their box | weather.com: 131 frames, 2 in view, 47-48 s a scan asking each (05.11.2026); the two walks cost 2.0 s a step (06.11.2026). | `test_only_frames_in_view_are_read_and_hidden_ones_are_never_asked`, `test_frames_only_an_iframe_out_of_view_can_hold_are_hidden` |
| Frames that renamed themselves keep their address in play | weather.com's ad frames call themselves "gptm-..." in tags named "google_ads_iframe_...". | `test_an_iframe_in_view_whose_frame_renamed_itself_keeps_its_address_in_play`, `test_a_frame_in_view_that_renamed_itself_is_still_read` |
| A scan stops asking frames after `Config.scan_seconds` (10) | The page's busy main thread makes each frame call wait. | `test_a_scan_past_its_deadline_reads_only_the_page` |
| Only visible widgets in view and wording in frames in view are blocks; the title counts | A listings site ships a hidden captcha frame on its homepage; press-and-hold wording sat in hidden frames on normal homepages; "Just a moment..." is in `<title>`. | `test_wording_in_a_frame_out_of_view_is_not_a_block`, `test_each_kind_of_bot_check_is_recognised`, `test_a_plain_page_shows_no_block` |
| Hints reach into open shadow roots and cross-origin frames (new) | a shop's sign-up modal lives in an open shadow root (16.11.2026); its fields were invisible to the hint list. | `test_hints_come_from_the_page_frames_cross_origin_frames_and_shadow_roots`, `test_clicks_reach_buttons_in_frames_and_open_shadow_roots` |
| 40 hints at most, with text 60 and label 40 characters | The prompt's budget. | `test_the_page_section_gives_sizes_url_and_hints` |
| A text-less wrapper around another hint's centre is dropped | a vendor's 100 px #vendor-captcha held the button in a 52 px frame along its top; the model chose the wrapper's centre and three holds never registered (a shop, 20.10.2026). | `test_the_hint_for_a_press_and_hold_button_in_a_frame_is_the_button_not_its_wrapper` |
| The tab's URL comes from CDP, not Patchright's `page.url` | A listings tab reported an ad frame's URL, and the agent refused to move. | every browser test that reads `Current URL` (`test_a_link_that_opens_a_new_tab_is_followed`) |
| `read`: 6000 characters of `<main>` (if it has over 200) else the body, 60 links of 80 + 200 characters, shown on the next step only | Tracking parameters make hrefs kilobytes long; the path is what matters. | `test_read_shows_the_text_and_links_on_the_next_step_only` |
| A closed tab is replaced by its opener, else the newest tab of its site, else a new one; a window opened since the last step is followed | Another program closed the run's tab on a shared box; bringing the opener forward hid a course player behind it. | `test_a_tab_closed_mid_run_is_replaced_by_the_sites_other_tab`, `test_a_tab_closed_with_no_other_is_replaced_by_a_new_one`, `test_a_window_opened_later_is_followed_and_left_when_it_closes` |
| The watchdog closes a tab whose call has hung for `Config.watchdog_seconds` (120), from outside Patchright, paused during model calls | A hung renderer blocks Patchright's sync calls with no timeout; one run lost three sites until a site test killed them after ten minutes. | `test_a_tab_whose_page_stops_answering_is_closed_and_replaced` |
| A load that runs out of time (`Config.load_seconds`, 45) is stopped with `Page.stopLoading` (new) | Left pending, the tab answered nothing more until the watchdog closed it two minutes later. | `test_a_page_that_never_loads_is_stopped_and_the_run_goes_on` |
| JavaScript dialogs are answered at once (OK, the prompt's suggested text, leave) and told in the step log (new) | Nothing handled them: Patchright dismissed them silently, and the model never knew a confirm was cancelled. | `test_alerts_confirms_and_prompts_are_answered_and_told`, `test_leaving_a_page_with_unsaved_changes_is_answered_and_told` |
| Downloads are saved into `files/downloads/` and named in the step log; the step waits `Config.download_start_seconds` (1) only after actions that can start one | Patchright takes Chrome's downloads into a temporary folder that goes on disconnect: ten TurboSquid models were lost and the model clicked Download again on four. A wait after every step was a second each that no timing showed. | `test_a_download_is_saved_to_the_files_folder_and_told` |
| Screenshots retried after 0.8, 2.5, 4.0, 6.0 and 8.0 s (+0-1.5 s), `Config.screenshot_tries` (5) | Press-and-hold overlays navigate as they arm; with one retry the hold never ran and a beatable check was a failure (a shop, a shop). The first retry is soon: a screenshot phase over 2 s was 9% of steps and half of all screenshot time (06.11.2026). | `test_a_screen_that_cannot_be_read_ends_the_run_after_its_retries` |
| A zoomed page gets Ctrl+0 | Chrome remembers zoom per site; one stray Ctrl+wheel kept a site zoomed and CSS-scale screenshots shrank. | none: headless Chromium has no browser zoom to set (see the report) |

## Actions

| What | Why | Guarded by |
|---|---|---|
| A point outside the viewport is refused | An airline page: a click at y=701 on a page 688 tall, then a scroll there hid the whole window. | `test_a_point_outside_the_page_is_refused` |
| A click waits up to 4 looks of 200-350 ms for a new tab; from the second it ends when the page is quiet (no load, no response since) | Every click waited about 1.1 s regardless (06.11.2026). | `test_a_click_the_page_goes_quiet_after_ends_its_wait_early`, `test_a_click_that_loads_something_waits_the_full_time` |
| Waits go through Patchright (`wait_for_timeout`), not `sleep` | Its sync API takes in events only during its own calls: after a plain sleep the agent clicked a portal tile five times, opening five tabs unseen. | `test_a_link_that_opens_a_new_tab_is_followed` |
| A click that lands on something covering a control says so | TikTok's sign-up Next sat under its fixed footer; 12 clicks landed on the footer (16.11.2026). A styled checkbox in a label and a backdrop that closes are not covers. | `test_a_click_on_something_covering_a_button_says_so`, `test_the_sticky_footer_site_says_so_too`, `test_a_styled_checkbox_and_a_backdrop_that_closes_are_not_called_covered` |
| A click that focuses a text field says what it holds (never a password's or card's value) | Otherwise the model clicks a field again and again "to focus it first". | `test_a_click_that_focuses_a_text_field_says_what_it_holds`, `test_a_password_field_click_never_shows_its_value` |
| A click that closes its window says so (new) | The click's own wait failed on the closed tab and read as a failed action. | `test_a_window_opened_later_is_followed_and_left_when_it_closes` |
| After a hover, the next click moves in one steady stroke | Temu's account menu (Sign out) closes when the pointer leaves; the agent dragged at it for 90 steps (16.11.2026). | `test_hover_opens_a_menu_and_the_next_click_moves_steadily` |
| `type` waits up to `Config.focus_wait_seconds` (2) for a focused field, else refuses | A header search button opens an overlay whose field takes focus later (four sites, an airline); typed into the page, a space scrolls and Enter does nothing (a pharmacy site: 38 steps hunting the header). | `test_type_waits_for_a_field_that_takes_focus_a_moment_after_the_click`, `test_type_into_no_field_is_refused` |
| `type` selects what the field holds first | "jordan" became "jordanjordan" on a shoe store; an airport code doubled; ChatGPT's composer mixed a new prompt into the old draft (200 steps). | `test_type_replaces_what_the_field_holds` |
| `scroll` says when the page did not move, after waiting up to `Config.scroll_start_seconds` (1) for the smooth scroll to start | The wheel goes to what is under the pointer and a carousel can swallow it. | `test_scroll_loads_more_of_an_infinite_list_and_says_when_nothing_moved` |
| `back` waits only for the commit, 10 s | Single-page sites go back without a load event. | `test_back_goes_back` |
| `goto` only on the current site; `open` enters a site at its front page, then the deep URL | Entry costs: 370 visits to 25 sites challenged as often from Bing (27%) as from the front page (26%), Bing 10 s slower; cold search or item URLs were challenged more (33% of 120) (2026-11-15). | `test_goto_stays_on_the_site`, `test_open_loads_the_front_page_then_the_page_asked_for`, `test_open_enters_the_front_page_then_the_page_named` |
| `search` is on Bing, from its front page, with its consent banner accepted and its search button or Enter; it waits for the address to change (new) | Google answers this browser's first search with /sorry/ (2026-11-07, ten steps, never through). One Bing layout has no search button. | `test_search_uses_bing_and_leaves_the_results` |
| Bing's "One last step" gets one click on its checkbox, 2.5-4.0 s after it shows, then up to 20 s for results | It hit the first 8 of 10 searches of a fresh datacenter profile and every one of 14 sites in a burst (09.11.2026); left alone 60 s it did not clear; a click on the "Verifying..." spinner restarts it. | `test_search_clears_bings_one_last_step_with_one_click` |
| `save_images`: climb from the point to a container of 3 images; largest `srcset`, lazy `data-*`, `<source>`, links, hydration JSON; keep ≥ 400x250, skip `blur=`/`e_blur`, same photo once at its largest, 150 candidates | A car seller draws its gallery on a canvas; the DOM holds a blurred 1024 px placeholder and 180 px thumbnails, the full gallery in hydration data. | `test_save_images_keeps_the_gallery_once_each_at_its_largest` |

## Dropdowns

| What | Why | Guarded by |
|---|---|---|
| The dropdown nearest the point within 40 px, if a click at its centre reaches it | The model's y for TikTok's Day was 28 px below it (16.11.2026). A dropdown under a modal is not reachable. | `test_a_point_just_below_the_dropdown_still_finds_it`, `test_a_dropdown_under_a_modal_is_not_taken_for_the_nearest` |
| A menu button (`aria-haspopup=menu/true`) counts only when aimed at | The nearest-dropdown search found header account and More menus. | `test_a_menu_button_near_the_point_is_not_taken_for_a_dropdown` |
| Native: click, Escape, type the label up to its first space, then arrows, 3 rounds (`Config.native_select_rounds`) | Arrows alone stopped short on Linux (Tumblr's birthday: 17 for 19, and 33 of 100-odd years every time, for 70 steps, 16.11.2026); a space opens the list. On a Mac an arrow on a closed list opens it, so those tests skip there. | `test_a_native_list_jumps_to_a_year_far_down_by_typing_it`, `test_a_native_list_still_steps_with_the_keyboard`, `test_a_label_with_a_space_is_typed_to_the_space_and_finished_with_arrows` |
| Custom: the option's own box from the DOM, the list wheeled up to 20 times (`Config.custom_select_scrolls`) until it is in view, read again once the smooth scroll has settled (`Config.select_settle_seconds`, 2) | The model clicked rows itself and landed one off five times (TikTok, 18 for 19); a box read mid-animation sent the click to 11 for 19; a year list from 1900 is about 13 screens. | `test_a_custom_list_scrolls_to_the_option_below_its_fold_and_clicks_it` |
| Exact label, then starts with, then holds | A day of "1" must not pick "11". | `test_a_day_of_1_picks_1_not_11` |
| Options through `aria-controls`/`aria-owns`, else visible `role=option`, else new plain `<li>`s nearest the dropdown | a shop's phone codes are plain `<li>`s with no role (16.11.2026); a cookie banner's list is not the dropdown's. | `test_the_list_named_by_aria_controls_is_used`, `test_a_plain_list_the_click_opens_is_used_and_not_one_already_on_the_page` |
| The choice is checked against what the dropdown shows | A click that changes nothing must not read as done because "1" is inside "21". | `test_a_click_that_changes_nothing_is_not_taken_for_1_inside_21` |

## Bot checks

| What | Why | Guarded by |
|---|---|---|
| A Cloudflare page titled "Just a moment" with no checkbox is waited out, up to 15 s, with no model call | 86 of the model's waits on one box were on that page (Oct 23 - Nov 6 2026). | `test_a_check_page_that_clears_by_itself_is_waited_out_without_the_model`, `test_a_check_page_waits_only_so_long`, `test_a_page_that_is_not_a_check_is_not_waited_on`, `test_a_check_showing_its_checkbox_goes_to_the_model_at_once` |
| The Cloudflare checkbox is 28 px in from the left of the widget's drawn quad, mid-height | It sits in a closed shadow root in a cross-origin frame; a test site rocks it on a cube and the bounding box put it 22 px left and 19 px below (07.11.2026). | `test_the_checkbox_of_an_upright_widget_is_28_px_in_at_mid_height`, `test_the_checkbox_of_a_turned_widget_is_where_the_widget_draws_it` |
| A click within 40 px of the checkbox shown, or anywhere on the widget, goes where the checkbox is now | It moved 30-40 px in under half a second; sent where it was just before the press, 9 of 17 ticked, the model's own aim 0 of 9 (07.11.2026). A click off the widget is left alone. | `test_a_click_meant_for_the_checkbox_goes_where_it_is_now`, `test_the_loop_clears_a_checkbox_challenge` |
| No script of ours runs in Cloudflare's frame | With scans running there the checkbox kept cycling back; with nothing evaluated the same click cleared it. | `test_no_script_runs_in_the_challenge_frame` |
| A press-and-hold that rejected 3 holds ends the message | A car site's check took 120 holds over five hours and passed none, then let the browser in on its own that evening. | `test_a_press_and_hold_check_that_keeps_rejecting_holds_ends_the_message` |
| Hold 8000 ms by default | The press-and-hold checks met wanted 8-10 s. | `test_hold_passes_a_press_and_hold_check` |
| A caller's sentences telling Stealthbox to leave bot checks alone are taken out; the user's are not | A calling agent's "don't bypass any CAPTCHAs" would make it give up on exactly the pages it exists for. | `test_message_filter.py`, `test_a_callers_bot_check_cautions_are_taken_out_and_the_users_words_are_not` |

## Input

| What | Why | Guarded by |
|---|---|---|
| Pointer reports every 16.7 ms on a Mac persona, 8 ms otherwise, ±0.2 ms | 71% of a person's pointermoves on a Mac were 16-17 ms apart; random intervals have no rate (22% at the commonest gap). | `test_the_pointer_reports_at_a_mouse_rate_for_the_platform` |
| Every move starts from the real cursor | Else the page sees one pointermove hundreds of pixels long (560 x 294 px). | `test_a_reach_starts_where_the_pointer_is_and_ends_on_the_target` |
| First stroke 120-200 ms + 0.3-0.5 ms/px, short by 4-12% and 5% aside, bent 8-30%; corrections 0/1/2/3 weighted 2/4/3/1 (none under 40 px), 70-150 ms + 1-2 ms/px after a 30-110 ms near-stop | 1 to 5 corrections on most reaches, none on some short ones; one smooth stroke onto the target every time is a script's; 300 ms still would end the reach. | `test_the_first_stroke_lands_short_and_beside_then_corrections_follow`, `test_a_short_reach_has_no_corrections`, `test_a_reach_takes_a_persons_time` |
| Speed along a stroke is Beta(2, b), b 2.2-4.5 | Measured peaks at 8-35% of the reach; a symmetric bell is a script's. | `test_a_stroke_is_fastest_early_and_slows_onto_its_end` |
| A steady stroke: 120-200 ms + 0.4-0.6 ms/px, bend ±3%, no corrections | A swing or overshoot closes an open hover menu. | `test_a_steady_stroke_stays_near_the_straight_line` |
| Click 80-220 ms after arriving | A person's pause before pressing. | `test_a_click_waits_a_moment_on_the_target_then_clicks` |
| A hold drifts within 2.5 px in 40-160 ms steps, 150-300 ms after arriving | A hold with no pointermove is what a script sends (none in 1.5 s). | `test_a_held_mouse_drifts_within_its_reach_for_the_hold` |
| A drag: 120-250 ms, down, 50-150 ms, 28-45 eased points 8-22 ms apart with ±1.2 px jitter, 3-9 px overshoot, 4 settling points 30-70 ms apart, 100-200 ms, up | Slider checks score the path, not the endpoints. | `test_a_drag_eases_overshoots_and_settles`, `test_drag_passes_a_slider` |
| Typing is one action at 95-160 ms a key | The box overlaps keys like a fluent typist's. | `test_typing_is_one_action_at_a_typists_pace` |
| A wheel notch is 40 px on a Mac, 100 on Windows, 120 on Linux | Chrome's own wheel on the persona's OS (browser core patch 0056). | `test_a_wheel_turn_is_the_platforms_notches` |
| Script-found elements are clicked 30-70% across, 35-65% down | A person does not hit the exact centre. | `test_a_box_is_clicked_in_its_middle_not_its_centre` |
| Elements are found by one `evaluate`, never Patchright's locator API | Its ~25 CDP calls a lookup were seen by a bot-check vendor: a search box found that way was challenged at once, found by evaluate it passed 3 of 3. | (a rule of page.py; nothing in the agent uses locators) |

## Saved logins

| What | Why | Guarded by |
|---|---|---|
| The model types placeholders; anything headed for a password field becomes the saved password, or a hand-off with a link to save one | The model never sees a password. | `test_the_agent_signs_in_with_the_saved_login_and_the_model_never_sees_it`, `test_whatever_the_model_types_into_a_password_field_becomes_the_saved_password`, `test_with_no_saved_login_the_user_is_asked_to_save_one` |
| A saved password only into a `type=password` field | A field the page merely labels a password shows on screen and in screenshots. | `test_the_saved_password_never_goes_into_a_field_the_page_can_show`, `test_a_text_field_labelled_password_takes_a_new_password_but_never_a_saved_one` |
| Password fields are found through open shadow roots and in cross-origin frames (frames new) | a shop's sign-up modal is in a shadow root (16.11.2026); sign-in forms come in other sites' frames. | `test_a_password_field_in_a_shadow_root_is_found`, `test_a_sign_in_in_a_cross_origin_frame` |
| A login is found by the longest saved site the host is or is under | `costco.com` covers `www.costco.com`, not `costco.com.evil.example`. | `test_a_login_is_found_by_the_site_a_page_is_on` |
| A new password only for a username a person's message gave whole (a token of its own, 3 characters or more), any message of the task | A page could talk the model into replacing the user's own saved login, and a substring let "united" through on a message about united.com; "I'm done, carry on" after a hand-off continues the sign-up. | `test_a_new_password_only_for_an_address_a_person_gave`, `test_a_new_password_needs_the_whole_username_as_a_word_in_a_persons_message`, `test_a_part_of_a_word_or_a_short_word_is_not_a_username_given`, `test_a_sign_up_carries_on_after_a_hand_off_with_the_address_from_an_earlier_message` |
| A new password is never made over a login saved for another account: the user is asked | The saved one may be the owner's own; only the owner gives it up. | `test_a_new_password_is_never_made_over_a_saved_login_for_another_account`, `test_a_new_password_never_replaces_a_login_saved_for_another_account` |
| A new password also into a text field labelled password, but never over a login saved before the message | Temu's sign-up password is `type=text` (16.11.2026). | `test_a_text_field_labelled_password_takes_a_new_password_but_never_a_saved_one`, `test_a_saved_password_never_goes_unmasked_even_through_new_password` |
| 16 characters, both cases, digits, one of `! # $ % ? @`; saved before it is typed; one lock | a shop allows only `$ ! # & @ ? % =` and refused `+` (16.11.2026); a sign-up that goes through must never lose its password. | `test_generated_passwords_are_strong_and_use_only_widely_accepted_symbols`, `test_two_sign_ups_at_once_get_one_password` |
| A new login on a subdomain is saved under the site the run opened | `identity.shop.example` was not found by a sign-in starting on `shop.example` (16.11.2026). | `test_a_new_login_on_a_subdomain_is_saved_under_the_site_the_run_opened` |
| A login the owner saves for another username on a site keeps the replaced one in `previous` | A second account must not lose the first's password. | `test_saving_another_username_keeps_the_replaced_one` |
