"""The box: the browsers, their displays and the control server, inside the container.

    supervisor   the first process: prepares the box, starts and restarts the rest
    server      the control server (port 9222): CDP front, input, session browsers, egress
    browsers    the main browser and the session browsers (bots' and the smoke test's), their record across restarts
    launcher    the child that hands the core its persona and drops to the browser user
    persona     what a page measures of the machine; chrome: the core's flags and profile
    displays    X server, window manager and RFB server per browser
    input       native input; geometry: where a page's viewport is on the display
    resting     freezing idle browsers' front tabs, and waking them
    egress, geoip, proxy_relay, udp_answer   which way traffic leaves, and how it looks there
"""
