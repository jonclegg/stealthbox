# The box: what a site can observe, and what was learned

Every measure that decides how the box's browser looks to a website, where it lives now,
what detection it answers, and the test that guards it. Unit tests are in `tests/unit/`
(run by `pytest`); tests marked `box` are in `tests/box/` and run inside the built image.

The persona config and Chrome's command line are pinned against Stealthbox 1's launch
chain: `tests/support/box/make_persona_fixtures.py` ran that code for 67 cases (seeds,
display sizes, personas, GPUs, architectures, proxies, locales) and stored what Chrome got
in `tests/unit/box_fixtures/persona_cases.json.gz`. The tests in `test_box_persona.py`
hold the box to it. Three arguments were left out on purpose and only those
(`test_the_arguments_differ_from_the_old_ones_only_where_meant`): `--disable-dev-shm-usage`
(the container's /dev/shm is 2 GB), a second copy of `--ignore-gpu-blocklist`, and empty
`--enable-features=`, `--disable-features=`, `--disable-blink-features=`.

## Protocol and automation traces

| Measure | Where | Answers | Test |
|---|---|---|---|
| Patchright 1.63.0, never `Runtime.enable` | `pyproject.toml` pin | vendors' pages that must issue a new token stayed blank under Playwright | `test_box_patchright.py::test_patchright_is_pinned_to_the_version_the_fixes_are_for` |
| Six driver fixes: closed main session ignored; `Fetch.enable` only when a route needs it (a store's results 2/5 loads with, 5/5 without); service workers out of auto-attach (detector `service worker kept alive`: 30 s vs 120 s); no focus emulation (`two tabs focused`: 15/15 vs 0/15); no default media emulation; downloads folder 1733 | `box/patchright_fixes.py`, run in `box/Dockerfile` | each in its docstring | `test_every_fix_applies_cleanly_to_the_pinned_driver`, `test_each_fix_removes_what_a_page_could_notice` |
| Input is real X11 events, never CDP `Input.*` | `box/input.py`, `POST /input` | the OS input pipeline a page can tell from CDP's | `tests/box/test_input.py::test_a_click_lands_on_its_element_held_like_a_finger` (passes in the image) |
| Page values the box needs (innerWidth) read in an isolated world `stealthbox-input` | `box/cdp.py::isolated_inner_width` | a page's own getter seeing or bending the read | `test_box_server.py::test_input_lands_on_the_tabs_display_and_answers_the_real_cursor` (the fake Chrome refuses a read in the page's world) |
| CDP on 127.0.0.1 only; Chrome as uid 1500 with no `STEALTHBOX_`/`COMPOSE_`/TOKEN/SECRET/PASSWORD/PASSWD/KEY variable | `box/chrome.py::environment`, `box/launcher.py::run`, `box/compose.yml` | a page reading `/data` secrets through a file input, downloads anywhere | `test_chrome_gets_no_secret_from_the_environment`, `test_the_core_runs_as_the_browser_user_with_only_the_plans_environment`, `test_only_loopback_ports_are_published`; in the image `test_chrome_runs_as_the_browser_user_without_the_boxs_settings` (passes in the image) |
| Persona config on descriptor 3, unlinked (`--fury-fp-fd=3`) | `box/launcher.py::hand_over` | the config readable on disk | `test_the_config_is_on_descriptor_3_and_nowhere_on_disk` |
| First tab focused after launch (`Page.bringToFront`) | `box/cdp.py::focus_first_tab` | `document.hasFocus()` false on first scripts (detector `page focus`) | `test_a_launch_hands_the_launcher_the_whole_plan`; in the image `test_no_automation_trace_shows` (passes in the image) |
| No `navigator.webdriver`, no cdc globals | the core (patch 0300) and Patchright | automation globals | `tests/box/test_persona.py::test_no_automation_trace_shows` (passes in the image) |
| `Page.bringToFront` before input; a resting browser woken before input | `box/server.py::handle_input` | input to a hidden or frozen page | `test_input_lands_on_the_tabs_display_and_answers_the_real_cursor`, `test_a_command_that_uses_the_browser_wakes_it_first` |

## Input realism

| Measure | Where | Answers | Test |
|---|---|---|---|
| Button held 60-140 ms (xdotool's own click: 1 ms) | `input.py BUTTON_HOLD_SECONDS` | a vendor challenged every run that clicked that way | `test_a_click_moves_first_and_holds_the_button`, `test_button_holds_spread_over_60_to_140_ms` |
| Key held 70-170 ms as planned (xdotool's: 0-11 ms); a page sees that plus 12-14 ms for each key command from the key's down to its up, 100-285 ms when typing fluently (see Running the image) | `input.py KEY_HOLD_SECONDS` | as above | `test_a_key_combination_is_held`, `test_typing_holds_each_key_and_shift_around_the_shifted_one`; in the image `test_typing_keeps_every_key_with_human_holds_and_overlaps` (passes in the image) |
| One typing timeline: down-to-down gaps log-normal around `delay_ms` (sigma 0.35, at least 35 ms), +0.10-0.35 s after a space 30 % of the time, keys overlapping (a person: 27 of 28 keys pressed while another was down) | `input.py::typing` | keys pressed one at a time never overlap | `test_typing_gaps_follow_the_typists_pace`, `test_fluent_typing_overlaps_keys` |
| Shift pressed 40-110 ms ahead, released 10-40 ms before the next unshifted key, held across a run (xdotool: within 0-2 ms) | `input.py::typing` | no hand does 0-2 ms | `test_shift_is_held_across_a_run_of_shifted_keys` |
| A key is not pressed again while down | `input.py::typing` | X drops the press ("Hello" typed "Helo") | `test_a_key_held_down_is_not_pressed_again_until_released` |
| Characters off the keymap with `xdotool type` | `input.py::typing` | a separate down and up dropped ñ | `test_typing_off_the_keymap_uses_xdotool_type` |
| Wheel notches in flicks of 2-6, gaps log-normal around 40 ms (12-140 ms), 120-320 ms between flicks (xdotool --repeat: exactly 60 ms; its click waits ~100 ms) | `input.py::wheel_notches` | a metronome rhythm (variation 0.14 with a uniform spread) | `test_wheel_notches_come_in_uneven_flicks` |
| Wheel notch 40 px (Mac) / 100 px (Windows) where X11's is 120 | persona `input.wheelNotchPixels` (patch 0056) | wheelDeltaY / deltaY was -1, Linux's | `test_the_persona_config_equals_the_old_launchers`; in the image `test_the_wheel_scrolls_in_the_personas_notches` (passes in the image) |
| All of one request's steps in one `xdotool -` process | `input.py::run_script` | per-command processes held a 50-120 ms key 850 ms under load (X auto-repeat) | `test_the_steps_become_one_script` |
| Origin from the real window bounds: border = (width x dsf - innerWidth x zoom) / 2 within [-dsf, 8 dsf], viewport flush with the window bottom; 409 for pinch zoom or a pane beside the page | `box/geometry.py` | the page's own screenX/Y are the persona's | `TestViewportOrigin`, `test_input_refuses_a_pinch_zoomed_page_and_a_pane_beside_it` |
| The answer's `cursor` is the real pointer, in viewport CSS pixels | `input.py::pointer` | a next path starting where the pointer is not | `test_the_pointer_is_answered_in_viewport_css_pixels`, `test_no_actions_just_reads_the_cursor` |
| Window maximized; openbox margins are the persona's menu bar / Dock / taskbar (Linux: a 25 px top panel); one desktop; nothing bound on the root window or the keyboard | `chrome.py::openbox_config`, `browsers.py::Launcher.reserve_desktop` | un-maximized Chrome keeps a 4 px frame (events at +4, window at 0); a stray wheel below the window switched desktops and emptied the display (a whole shard's Bing entries failed); openbox's key bindings closed or hid windows | `test_the_openbox_desktop_equals_the_old_one`; in the image `test_the_screen_is_the_display_and_the_window_fills_the_available_area`, `test_the_main_browsers_window_is_maximized_on_one_desktop` (passes in the image) |
| Idle browsers rest: front tabs frozen so pages read `hidden`; woken by thaw then minimize/restore of every window, the active one last | `box/resting.py` | CarGurus 1.08 cores, 0.03 frozen; a thawed page reads hidden until its window's visibility changes | `TestResting` (8 tests) |
| Waking methods: `Input.*`, `Emulation.*`, `Runtime.evaluate|callFunctionOn`, `Page.navigate|reload|captureScreenshot|bringToFront|printToPDF|handleJavaScriptDialog`, `Target.createTarget|activateTarget`, `Browser.setWindowBounds`, in the first 300 characters; not `DOM.*` | `cdp.py WAKING_METHOD` | Patchright's own DOM queries on ad frames kept unused browsers awake | `test_commands_that_use_the_browser_wake_it`, `test_reading_tabs_and_draining_a_connection_do_not`, `test_a_method_far_into_a_message_is_not_looked_for` |
| A watched display (a connection to its RFB socket, in `/proc/net/unix`) keeps its browser awake | `resting.py`, `browsers.py::watched_screens` | the live view showing a frozen frame | `test_someone_watching_a_display_wakes_its_browser`, `test_a_watched_screen_is_a_unix_socket_with_a_connection` |
| Each display's RFB server listens on a unix socket in `<run>/screens` (root's alone, 0700) and on no TCP port: `-rfbport 0` and `-rfbportv6 0` | `displays.py::rfb_server_command`, `supervisor.py::clear_previous_run` | x11vnc with no password on 127.0.0.1:590x let any page in any browser in the box (its library answers WebSocket handshakes) watch or drive a display; with `-rfbport 0` alone the image's x11vnc (built to listen on IPv6 too) still served the main display on [::]:5900, on the linux host kind's IPv6 network, reachable from the host at the box's IPv6 address (2026-11-21); `-noipv6` did not close it | `test_each_display_serves_its_screen_on_a_unix_socket_of_its_own_and_no_port`, `test_a_previous_containers_leftovers_are_cleared`; in the image `test_the_screens_are_root_s_alone`, `test_ports_are_bound_as_documented` |

## Identity and fingerprint

| Measure | Where | Answers | Test |
|---|---|---|---|
| Catalogue machine whose screen is the display, weighted pick by `mix(seed) % 1e6` | `persona.py::choose_machine` | a screen a page measures that the window is not on | `test_the_persona_config_equals_the_old_launchers` (67 cases), `test_the_seed_keeps_the_machine`, `test_a_display_no_catalogue_machine_has_stops_the_box` |
| Fury's `mix`/`sub_seed`; a seed word hashed (int() of a word stopped the browser) | `persona.py` | noise that differs from Fury's agent | `test_fury_sub_seeds_are_pinned`, `test_a_seed_word_is_hashed_and_a_number_stays_a_number` |
| Seed kept in the profile; task browsers take the main one's | `browsers.py::persistent_seed` | a returning profile's cookies from a new device | `TestSeeds` |
| Noise: canvas seed and deviceId salt only | `persona.py::catalogue_config` | clientRects noise off the 1/64 px grid (224.9845 vs 224.9844); audio noise turns the host's value (124.0434748024636, an M-series Mac's) into one no machine answers | fixtures |
| `chromeHeightDelta` removed | as above | toolbar 87 vs 89 px: screenY - clientY 2 px off, a vendor challenged every mouse-moving run | fixtures |
| `deviceMemory` removed | as above | header 16 vs JS 8 | fixtures |
| `fontsHidden` + every family under /usr/share/fonts + Arimo, Tinos, Cousine | `persona.py::image_font_families` | Liberation Sans rendered in a macOS profile; croscore names answered as Arial etc. | fixtures, `test_the_image_fonts_hidden_include_the_croscore_names`; in the image `test_the_image_fonts_are_hidden_and_the_personas_answer` (passes in the image) |
| `formFactors ["Desktop"]`, translate service on, brands/fullVersionList/UA for Chrome 156 with GREASE `Not:A-Brand/8` | `persona.py` | `[]` vs `["Desktop"]`; HTMLAnchorElement 33 vs 32 members; a beta version blocked by exact version | fixtures; in the image `test_the_user_agent_and_client_hints_are_chrome_156` (passes in the image) |
| Mac: measured WebGL/WebGL2, voices, system colors, webauthn, keyboard, barcode formats, WebRTC codecs, HEVC + per-chip hardware decoders (M1-M5), no hardware encoders, Bluetooth, cpuPerformance tier | `persona.py`, `personas/mac-measured.json` | claiming encoders made isConfigSupported say yes and encoding fail | fixtures |
| Windows: `fontsLocalStandIns`, three system voices before Chrome's 19 network voices | `persona.py` | no voices: CreepJS "blocked" | fixtures |
| WebGPU adapter: not a fallback, bgra8unorm, subgroups by vendor; on a host GPU the catalogue adapter of that GPU's maker and generation and no Apple renderer strings | `persona.py` | Apple adapter beside an Intel WebGL renderer (BrowserScan, Pixelscan, Fingerprint); Apple renderer over Mesa failed a vendor on two retail sites | fixtures (four GPU makers) |
| Linux persona: brands, 48 kHz / 512 frames, network voices, Intel llvmpipe's 16/2 samples, HEVC and H.264 hardware decode, WebRTC receive codecs | `persona.py::linux_config` | container's 44.1 kHz; 19 vs 22 WebRTC receive codecs; HEVC canPlayType "" | fixtures |
| Default fonts in Preferences (Mac: Times/Helvetica/Menlo/Apple Chancery/Papyrus; Windows: fixed Courier New) | `chrome.py::prepare_profile` | Linux Chrome takes cursive and fantasy from its own defaults | `test_the_profile_preferences_and_gpu_cache_marker_equal_the_old_ones` |
| Chrome's password manager off on every persona (the Linux persona used to keep it on) | `chrome.py::prepare_profile` | "Save password?" after typed logins, a second copy | `test_password_saving_is_off_on_every_persona` |
| Flags per persona (`--test-type`, `--disable-field-trial-config`, `--deny-permission-prompts`, `--hide-crash-restore-bubble`, `--use-fake-device-for-media-stream`, `--start-maximized`, Mac/Windows feature switches and counter-switches, `--force-color-profile=display-p3-d65` and DPR 2 on Mac, SwiftShader switches with 2D canvas off, `--use-vulkan`, llvmpipe's ANGLE GL, the GPU blocklist kept only in SwiftShader) | `chrome.py::arguments` | the unsupported-flag bar shrinking the page; field trials forcing features stable Chrome ships off; permission bubbles and the restore bubble eating clicks; experimental WebGPU interfaces; SwiftShader 2D canvas's ~300 ms first draw a vendor times; SwiftShader WebGPU compute 68-100 ms | `test_chromes_arguments_equal_the_old_launch_chains` (67 cases) |
| GPU cache emptied when the Vulkan backend changes | `chrome.py::clear_gpu_cache_on_backend_change` | SwiftShader's cache crashed the GPU process on an Intel laptop (exit 139 x3), WebGL off | `test_the_gpu_cache_is_emptied_when_the_vulkan_backend_changes` |
| Intel llvmpipe first on the library path; refused if missing | `chrome.py::environment`, `check_rendering` | | `test_the_library_path_equals_the_old_one`, `test_the_intel_llvmpipe_must_be_in_the_image` |
| Widevine fetched into the profile before the first launch | `supervisor.py::fetch_widevine` | detector "no Widevine" until a restart | `test_widevine_is_fetched_into_the_profile_before_the_first_launch` |
| Fonts per persona: windows-fonts.conf (`<prefer>`), linux-fonts.conf + Ubuntu's CJK aliases, mac-fonts.conf + GTK `.SF NS 13`; Selawik, Ubuntu, Ubuntu's Noto Emoji, Droid Fallback, Liberation Narrow | `supervisor.py::install_fonts`, `box/fonts/`, `box/Dockerfile` | Pixelscan's osFontsStatus "Masking detected"; Debian's emoji one pixel off | `test_each_persona_gets_its_fontconfig`, `test_the_macos_persona_needs_a_macs_fonts`, `test_the_prebuilt_parts_are_pinned`, `test_the_image_has_what_the_box_runs` |
| The persona is real: screen, window, WebGL, fonts, devices as configured | the core | | `tests/box/test_persona.py` (passes in the image) |

## Network

| Measure | Where | Answers | Test |
|---|---|---|---|
| Timezone, locale and position from the exit IP: echo services through the proxy, GeoLite2 by city, ipinfo for IPs placed only by country, locale map, 20 s deadline, a refusal (502) rather than a guess | `box/geoip.py` | a New York IP called Chicago: VPN with timezone_mismatch (2026-11-08) | `test_box_geoip.py` (12 tests); in the image `test_the_timezone_and_languages_are_the_exit_ips` (passes in the image) |
| A missing database never drops the exit IP | `geoip.py::GeoIP.place` | WebRTC falling back to the real IP behind a proxy | `test_no_exit_ip_stops_the_launch_and_the_proxys_own_address_stands_in` |
| Languages `[locale, language, en-US, en]` (en: `[locale, en]`); `--lang` the only locale switch Chrome gets | `persona.py::languages_for`, `chrome.py` | languages vs Accept-Language mismatch | `test_languages_follow_the_locale`, fixtures |
| Egress per browser for its life, chosen per site from the table; vendor cookies dropped when a site moves | `box/egress.py`, `stealthbox_botcheck.egress` | evidence in `closed/stealthbox_botcheck/egress.py` | `test_box_egress.py`, `test_box_egress_table.py`, `test_a_settled_report_moves_the_site_and_drops_the_vendors_cookies`, `test_a_task_browser_keeps_its_egress` |
| Egress reports only with the API token | `egress.py::has_api_token` | a page in the box posting to a shared table | `test_an_egress_report_needs_the_api_token`, `test_only_the_boxs_api_token_may_report` |
| The task browser limit counts browsers still starting; openbox's rc.xml is written through a temporary file of its own each time | two opens of different keys at once both passed the limit; two launches (threads of one process) shared a temporary name made from the process id, and one's replace failed with the other's half-written file in place | `test_the_task_browser_limit_is_kept_when_two_open_at_once`, `test_openbox_configs_written_at_once_from_threads_are_each_whole` |
| A proxy URL in a log has its login masked, a username-only token too | `proxy_relay.py::redact_proxy_url` | a proxy whose login is a token in the username was logged whole at every start | `test_without_password_unchanged` |
| The egress table is read and written off the control server's event loop | `egress.py` | its file lock may be held by another box sharing the table, and the server stopped answering while it waited | `test_a_report_waiting_on_the_tables_lock_leaves_the_event_loop_free` |
| WebRTC: `disable_non_proxied_udp` behind an unanswered proxy, Chrome's default otherwise | `persona.py::set_webrtc_policy` | the host's address behind a proxy (no policy); "blocked" in CreepJS with a policy and no proxy | fixtures (proxied, answered, direct) |
| UDP answered in the box: gid 42000, port 3479, nft redirect of IPv4 UDP, drop of IPv6 and other TCP; ICE checks unanswered | `box/udp_answer.py` | WebRTC from 203.0.113.10 while the page came from 198.51.100.14; no candidates at all | `test_box_udp_answer.py` (17 tests) |
| Proxy login through a local relay (CONNECT tunnels; plain HTTP `Connection: close`); SOCKS with a login refused | `box/proxy_relay.py`, `config.py::_proxy` | Chrome's login dialog; ERR_NO_SUPPORTED_PROXIES | `test_box_proxy_relay.py`, `test_a_proxy_with_a_login_goes_through_the_local_relay`, `test_a_setting_that_cannot_work_stops_the_box_naming_it` |
| Windows TCP SYN (TTL 129 to leave at 128, no timestamps, wscale 8, option order rewritten by nft); the box refuses to start without the sysctls | `box/windows-syn.nft`, `supervisor.py::check_tcp_fingerprint`, compose `windows-on-linux` | a retail bot check (2/2 with, 2/2 back without, 2026-10-24) | `test_the_windows_handshake_needs_its_sysctls`, `test_the_windows_syn_rule_reorders_the_options`, `test_the_host_kinds_carry_their_measured_settings` |
| Linux persona: tcp_rmem max 32 MB (wscale 10 like Ubuntu's kernel 7.0; 6.8 gave 7) | compose `linux` | the detector saw 7 against real Chrome's 10 | `test_the_host_kinds_carry_their_measured_settings` |
| IPv6 network for the Linux host kinds | compose | a bot check on an IPv6-only host stayed on "Just a moment..." for good (3 s with IPv6) | as above |
| intel-pci: only an HD 520 on the PCI bus for the llvmpipe host kind. The repository holds it as `box/intel-pci/0000-00-02.0` (a colon cannot be checked out or unpacked on Windows); `stealthbox start` copies it byte for byte to `box/pci-devices/0000:00:02.0`, which compose mounts on `/sys/bus/pci/devices` | `box/intel-pci`, `bin/stealthbox::write_pci_devices`, compose `linux` | the host's own devices: no Intel workarounds, different canvas | `test_the_intel_pci_bus_is_one_hd_520`, `test_the_pci_bus_the_software_block_mounts_is_the_hd_520_under_its_bus_address_byte_for_byte` |

## The box's own workarounds

| Workaround | Where | Why | Test |
|---|---|---|---|
| Chrome closed with `Browser.close`, terminated only after 10 s | `browsers.py::_close_browser` | SIGTERM lost ~30 s of cookies | `test_closing_a_task_browser_gives_back_its_display_and_profile_copy`, `test_a_browser_that_will_not_close_is_terminated` |
| Task browsers closed together, then the main one | `browsers.py::shutdown` | eight in a row outlasted the stop grace | `test_shutdown_closes_task_browsers_then_the_main_one` |
| A Chrome silent for 120 s (asked every 30 s, 10 s timeout) is killed and started again | `browsers.py::check_for_hangs`, `keep_up` | Chrome hung three hours under memory pressure | `test_a_silent_browser_is_killed_once_hung_long_enough`, `test_a_main_browser_that_died_is_started_again` |
| Browsers starting together get 45 s to answer | `config.py browser_start_seconds` | several took over 10 s | `test_a_core_that_exits_at_once_is_a_failed_start` |
| Display numbers taken the moment one is chosen | `browsers.py::open_task` | two browsers opening at once both chose :100 | `test_task_browsers_opening_together_take_different_displays` |
| Task browser profile copy without caches, Sessions, Singleton* | `browsers.py::PROFILE_COPY_SKIPS` | stale locks, the main browser's tabs | `test_the_profile_copy_leaves_out_caches_open_tabs_and_locks` |
| X locks of a previous container removed | `supervisor.py::clear_previous_run`, `displays.py::remove_stale_locks` | every launch died with "Missing X server" | `test_a_previous_containers_leftovers_are_cleared`, `test_stale_x_locks_are_removed` |
| Display polled until it answers, then openbox | `displays.py::start` | openbox before X never retried; `--start-maximized` a silent no-op | in the image `test_a_task_browser_runs_on_its_own_display_with_its_own_rfb_server` (passes in the image) |
| Xwayland `-ac` on a GPU | `displays.py::start_gpu_x_server` | rootful Xwayland refused the API ("Authorization required") | none (needs a GPU host) |
| The API restarted whenever it exits, under faulthandler | `supervisor.py` | it once aborted in native code and the box stayed up without it | `test_the_box_starts_in_order_restarts_the_api_and_stops_browsers_last`; in the image `test_the_api_starts_again_when_it_dies` (passes in the image) |
| Browsers outlive a control server restart and are taken up again | `browsers.py::adopt`, `processes.py` | | `TestTakingBrowsersUp`; in the image `test_the_main_browser_survives_a_control_server_restart` (passes in the image) |
| tini as PID 1 | `box/Dockerfile` | 455 crashpad zombies after a day | `test_the_image_has_what_the_box_runs` |
| /dev/shm 2 GB, memory ceiling 6 GB / 14 GB with swap | `box/compose.yml` | tabs crashed with 64 MB; a laptop filled RAM and swap, Chrome hung for hours | `test_it_runs_beside_an_older_stealthbox` |
| Origin guard on sockets and POSTs | `box/guards.py`, `server.py` | a page in the owner's browser opening CDP or posting a no-cors form | `test_box_guards.py`, `test_a_socket_from_a_foreign_page_is_refused`, `test_a_cross_site_post_never_reaches_a_route` |
| Every request, GET and socket included, must name this computer in its Host (a loopback name or address); forwarded headers are never read | `box/guards.py`, `server.py` | a page whose name is rebound to 127.0.0.1 reading `/json/list` (every tab's address and title), `/` and `/egress`, as Chrome's own CDP server refuses it | `test_a_request_for_any_name_but_this_computer_is_refused`, `test_a_socket_for_another_name_is_refused`, `test_this_computers_names_are_answered`, `test_forwarded_headers_never_name_the_socket_address` |
| The client's socket ends when Chrome's does | `cdp.py::proxy_socket` | a client believing it is still connected | `test_the_client_socket_ends_when_chromes_does` |

## Running the image

What the first builds and runs taught (2026-11-20 and 21, an a cloud host host without a GPU, the
`linux` host kind, `stealthbox2:test`, started with `bin/stealthbox start`). The box tests run
inside it with `python3 -m pytest -p no:cacheprovider -m box /tmp/box-tests`: all 23 pass,
except that the first click right after the box starts can fail (below).

| Learned | Where | Test |
|---|---|---|
| The core, bot-check module and llvmpipe are release assets of a private repository: an anonymous `curl` gets 404 at the core step. Download them with `gh release download` into one folder, serve it on 127.0.0.1, and build with `--network host --build-arg FURY_CORE_URL=http://127.0.0.1:<port>` (and `BOTCHECK_URL`, `LLVMPIPE_URL`); the pinned checksums still apply. `--network host` changes the build cache key, so every layer rebuilds (12 min, the two apt layers 9 of them) | `box/Dockerfile` | `test_the_prebuilt_parts_are_pinned` |
| Every package name in the Dockerfile installs on `python:3.12-slim` (Debian 13) and trixie-backports as written | `box/Dockerfile` | `test_the_image_has_what_the_box_runs` |
| Patchright's `page.evaluate` runs in an isolated world unless given `isolated_context=False`: the events page's `recorded` was "not defined", and a page's own globals were not what the test read. Box tests evaluate through `box_support.in_page` | `tests/box/box_support.py` | `test_box_tests_read_the_pages_own_world` |
| Root in the box has no CAP_SYS_PTRACE (Docker drops it): Chrome's `/proc/<pid>/environ` and fd links are "Permission denied" to root, and to the browser's uid with root's groups (the kernel compares gids too). Read them as user and group `browser` | `tests/box/test_processes.py` | `test_chromes_proc_entries_are_read_as_the_browser_user_and_group` |
| The core reads descriptor 3 to its end and closes it; the number is reused (seen: `/opt/fury/icudtl.dat`). That the config is on no disk is checked by no `/tmp/fury-config-*` left and no fd naming one | `box/launcher.py::hand_over` | `test_chrome_runs_as_the_browser_user_without_the_boxs_settings` |
| A key let go after Shift names itself unshifted (`!` goes down, `1` comes up): key events are paired by `code` | `tests/box/test_input.py` | `test_typing_keeps_every_key_with_human_holds_and_overlaps` |
| xdotool 3.20160805's `keydown` and `keyup` wait their default `--delay` (12 ms) after each event, also in a `xdotool -` script: five downs then five ups 0 ms apart arrived 13 ms apart (with `--delay 0`: under 1 ms). In a typing timeline the key's own down and every command between it and its up add ~13 ms to its hold, so a page saw holds of 100-285 ms where `typing` plans 70-170 ms. Stealthbox 1 sends the same commands, so a site sees what it saw before, and the input code is kept as it is: the test pins what a page sees, each hold within the plan's range plus 12-14 ms per key command from its down to its up (the commands counted from the page's own events). Replaying 3,000 typing timelines through that model of xdotool, every hold fell inside those bounds and the longest was 319 ms. Clicks are unaffected (`mousedown`/`mouseup`: a planned 60-140 ms hold measured 118 ms) | `box/input.py::typing`, `run_script` | `test_typing_keeps_every_key_with_human_holds_and_overlaps` (passes in the image with these bounds, 2026-11-21) |
| Start-up: `stealthbox start` to ready 25 s on a first start (Widevine fetched, GeoIP downloaded, new volumes), 20-26 s when an update recreates the container, 1.1 s on a running box; `docker restart` to `<run>/ready` 9.5 s; the seed survives `down`/`up` with the profile volume | `supervisor.py` | `test_the_box_is_ready_and_says_so` (passes in the image) |
| Chrome logs dozens of `dbus/bus.cc` "Failed to connect to the bus" lines at start: the box runs no D-Bus. Chrome starts and serves CDP regardless | the core | none |
| `/json/list` rewrites `webSocketDebuggerUrl` only; `devtoolsFrontendUrl` still names Chrome's own 127.0.0.1:51xx, as Stealthbox 1's did | `cdp.py::rewrite_socket_urls` | none |
| `docker cp tests/box <box>:/tmp/box-tests` into a box that already has the folder copies it to `/tmp/box-tests/box`, and pytest keeps running the old files: remove the folder first | `tests/box/conftest.py` | none |
| Start the box with the launcher, not `docker compose up` by hand: by hand, `STEALTHBOX_DATA_DIR` is unset and compose mounts `${HOME}/.stealthbox2/data`, which Docker creates as root | `bin/stealthbox` | `test_start_brings_the_box_up_and_says_it_is_ready` |
| A loaded page reaches the display a moment after `goto` returns; the surface tests start once the events page's target shows in a screenshot | `tests/box/test_surface.py` | `test_the_screenshot_is_the_page_at_css_pixels` |
| Chrome answers `Browser.setWindowBounds` before the window has its new size: a test that shrinks a window waits for the page's innerWidth to drop | `tests/box/test_surface.py` | `test_a_window_shrunk_below_the_minimum_is_maximized_again` |
| **Left as it is (input):** the first `/input` click after the box starts, sent as a move then an immediate press (`{"type": "click", "x", "y"}`, as `examples/drive_it_yourself.py` sends), lost its `mousedown` in the main browser in 4 of 7 fresh starts (and once, when the click came through, the wheel test right after it got fewer than six notches): the page saw one `mousemove`, then `mouseup` and no `click`. With a move a second earlier it arrived whole; every later click did, and a new task browser's first click did. The steps are Stealthbox 1's (`mousemove`, `mousedown`, `mouseup` in one `xdotool -` script); the agent's own clicks move along a path and settle first | `box/input.py::xdotool_steps` | `test_a_click_lands_on_its_element_held_like_a_finger` fails when it is the first input after a start |
| The console's live view against a real box (a headless Fury in a throwaway container on the host's network): signed in, started a task, Take over, the live view showed the task browser's display (the events page's target on the canvas), a click and "hello box" typed into it reached the page as trusted events, Hand back. `docs/images/console/real-box-*.jpg` | `console/live.js`, `api/handlers/viewer.py` | none in CI: run by hand |

What a page observes (2026-11-21, `linux` host kind, direct egress from the a cloud host host, read in
the page's own world), the same in the main browser and in a task browser:

| | |
|---|---|
| User agent | `Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/156.0.0.0 Safari/537.36` |
| platform, vendor | `Linux x86_64`, `Google Inc.` |
| Client hints | brands `Not:A-Brand/8, Chromium/156, Google Chrome/156`; full versions 156.0.8078.47; platform `Linux`, platformVersion empty, architecture `x86`, bitness 64, formFactors `["Desktop"]`, mobile false, model empty, wow64 false |
| webdriver, cdc globals | false, none |
| Screen, available area | 1920x1080, depth 24; available 0,25 1920x1055 (the 25 px top panel) |
| Window | outer 1920x1055, inner 1920x968, screenX/Y 0,25, devicePixelRatio 1 |
| Timezone, languages | `America/New_York` (the exit IP placed by ipinfo, country-only in GeoLite2), offset 300; `en-US`, `["en-US", "en"]` |
| Cores, memory, touch | 12 (the host's), deviceMemory 32, maxTouchPoints 0 |
| WebGL | `Google Inc. (Intel)`, `ANGLE (Intel, Mesa Intel(R) HD Graphics 520 (SKL GT2), OpenGL 4.6)`; WebGL2 MAX_SAMPLES 16 |
| Fonts (of 18 probed) | present: Ubuntu, Ubuntu Mono, DejaVu Sans, Liberation Sans, Liberation Sans Narrow, Noto Sans, Noto Color Emoji, Noto Sans CJK JP, Arial, Helvetica, Times New Roman, Courier New, Arimo; absent: Droid Sans Fallback (Latin text), Selawik, Segoe UI, WenQuanYi Zen Hei, Cantarell |
| Plugins | the five PDF viewers; pdfViewerEnabled true |
| Focus, visibility | hasFocus true, visible |
| Audio, voices, HEVC | 48000 Hz; 19 voices; HEVC `probably` |
