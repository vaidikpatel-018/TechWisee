"""
Preserved Step 2B vs Step 2C Baseline Evaluation Fixtures.

Separates original frozen Step 2B baseline survey fixtures cleanly from Step 2C
expected baselines so before-and-after ranking deltas remain permanently
reproducible without external files.
"""

# Frozen pre-Step-2C baseline outcomes (legacy MinMaxScaler + CosineSimilarity engine)
STEP2B_BASELINE_FIXTURES = [
    ("laptops", {"usage": "gaming", "budget": "under_120k", "priority": "performance"}, {"budget": True}, 12, ["lap-legion-5i", "lap-zephyrus-g14", "lap-xps-16", "lap-mbp-14-pro"], 84),
    ("laptops", {"usage": "programming", "budget": "under_150k", "ram": "16"}, {"budget": True, "ram": True}, 12, ["lap-xps-16", "lap-zephyrus-g14", "lap-mbp-14-pro", "lap-legion-5i"], 79),
    ("smartphones", {"usage": "photography", "budget": "under_90k", "camera_need": "pro"}, {"budget": True}, 12, ["ph-s24-ultra", "ph-oneplus-13", "ph-pixel-9-pro", "ph-iphone-16-pro"], 83),
    ("televisions", {"usage": "cinema", "budget": "under_150k", "room_light": "dark"}, {"budget": True}, 10, ["tv-sony-a95l-65", "tv-samsung-s90d-65", "tv-lg-c4-65", "tv-lg-c4-55"], 85),
    ("monitors", {"usage": "creative", "budget": "under_75k", "usbc_need": "yes"}, {"budget": True, "usbc_need": True}, 4, ["mon-apple-studio", "mon-dell-u2723qe", "mon-benq-pd2705u", "mon-lg-34wq75c"], None),
    ("cameras", {"usage": "video", "budget": "under_200k", "video_res": "4k60"}, {"budget": True}, 10, ["cam-nikon-z6iii", "cam-sony-a7iv", "cam-panasonic-s5ii", "cam-sony-a6700"], None),
    ("headphones", {"usage": "commute", "budget": "no_limit", "anc_need": "strong"}, {"budget": False}, 12, ["hp-bose-qc-ultra", "hp-senn-m4", "hp-beyer-dt770", "hp-sony-xm5"], 68),
    ("headphones", {"usage": "studio", "budget": "no_limit", "anc_need": "none", "connectivity": "wired"}, {"budget": False, "connectivity": True}, 3, ["hp-senn-hd600", "hp-beyer-dt770", "hp-ath-m50x"], 86),
    ("headphones", {"usage": "calls", "budget": "no_limit"}, {"budget": False}, 12, ["hp-bose-qc-ultra", "hp-sony-xm5", "hp-apple-app2", "hp-senn-m4"], 77),
    ("microphones", {"usage": "podcast", "budget": "no_limit", "connection": "usb"}, {"budget": False, "connection": True}, 8, ["mic-shure-mv7plus", "mic-rode-podmic-usb", "mic-rode-nt1-5g", "mic-elgato-wave3"], None),
    ("keyboards", {"usage": "coding", "budget": "no_limit"}, {"budget": False}, 10, ["kb-keychron-q1-max", "kb-hhkb-hybrid", "kb-nuphy-air75-v2", "kb-keychron-v1-max"], None),
    ("mice", {"usage": "esports", "budget": "no_limit"}, {"budget": False}, 10, ["mse-razer-dav3-pro", "mse-logi-gpx2", "mse-lamzu-atlantis", "mse-pulsar-x2v2"], None),
    ("speakers", {"usage": "desk_studio", "budget": "no_limit"}, {"budget": False}, 10, ["spk-sonos-era300", "spk-yamaha-hs5", "spk-sonos-era100", "spk-edifier-mr4"], None),
    ("speakers", {"usage": "portable", "budget": "no_limit"}, {"budget": False}, 10, ["spk-bose-soundlink-flex", "spk-sonos-era300", "spk-jbl-charge5", "spk-yamaha-hs5"], None),
    ("tablets", {"usage": "drawing", "budget": "no_limit"}, {"budget": False}, 10, ["tab-ipad-pro-m4-11", "tab-galaxy-s9", "tab-surface-pro11", "tab-ipad-air-m2-11"], None),
    ("gaming", {"usage": "competitive", "budget": "no_limit"}, {"budget": False}, 10, ["gam-steamdeck-oled", "gam-razer-wolverine-v3", "gam-elgato-streamdeck", "gam-elgato-hd60x"], None),
]

# Step 2C expected baseline outcomes (`step2c_weighted_utility_v2`)
STEP2C_EXPECTED_BASELINES = [
    ("laptops", {"usage": "gaming", "budget": "under_120k", "priority": "performance"}, {"budget": True}, 12, ["lap-legion-5i", "lap-zephyrus-g14", "lap-xps-16", "lap-mbp-14-pro"], 94.24),
    ("laptops", {"usage": "programming", "budget": "under_150k", "ram": "16"}, {"budget": True, "ram": True}, 12, ["lap-xps-16", "lap-mbp-14-pro", "lap-zephyrus-g14", "lap-framework-13"], 90.54),
    ("smartphones", {"usage": "photography", "budget": "under_90k", "camera_need": "pro"}, {"budget": True}, 12, ["ph-s24-ultra", "ph-oneplus-13", "ph-iphone-16-pro", "ph-pixel-9-pro"], 96.4),
    ("televisions", {"usage": "cinema", "budget": "under_150k", "room_light": "dark"}, {"budget": True}, 10, ["tv-sony-a95l-65", "tv-samsung-s90d-65", "tv-lg-c4-65", "tv-lg-c4-55"], 98.48),
    ("monitors", {"usage": "creative", "budget": "under_75k", "usbc_need": "yes"}, {"budget": True, "usbc_need": True}, 4, ["mon-apple-studio", "mon-dell-u2723qe", "mon-benq-pd2705u", "mon-lg-34wq75c"], None),
    ("cameras", {"usage": "video", "budget": "under_200k", "video_res": "4k60"}, {"budget": True}, 10, ["cam-nikon-z6iii", "cam-panasonic-s5ii", "cam-sony-a7iv", "cam-sony-a6700"], None),
    ("headphones", {"usage": "commute", "budget": "no_limit", "anc_need": "strong"}, {"budget": False}, 12, ["hp-sony-xm5", "hp-bose-qc-ultra", "hp-apple-app2", "hp-senn-m4"], 92.66),
    ("headphones", {"usage": "studio", "budget": "no_limit", "anc_need": "none", "connectivity": "wired"}, {"budget": False, "connectivity": True}, 3, ["hp-senn-hd600", "hp-beyer-dt770", "hp-ath-m50x"], 97.62),
    ("headphones", {"usage": "calls", "budget": "no_limit"}, {"budget": False}, 9, ["hp-sony-xm5", "hp-bose-qc-ultra", "hp-apple-app2", "hp-senn-m4"], 90.88),
    ("microphones", {"usage": "podcast", "budget": "no_limit", "connection": "usb"}, {"budget": False, "connection": True}, 8, ["mic-shure-mv7plus", "mic-rode-podmic-usb", "mic-samson-q2u", "mic-rode-nt1-5g"], None),
    ("keyboards", {"usage": "coding", "budget": "no_limit"}, {"budget": False}, 10, ["kb-hhkb-hybrid", "kb-keychron-q1-max", "kb-nuphy-air75-v2", "kb-wooting-60he"], None),
    ("mice", {"usage": "esports", "budget": "no_limit"}, {"budget": False}, 10, ["mse-razer-dav3-pro", "mse-logi-gpx2", "mse-lamzu-atlantis", "mse-pulsar-x2v2"], None),
    ("speakers", {"usage": "desk_studio", "budget": "no_limit"}, {"budget": False}, 10, ["spk-sonos-era300", "spk-yamaha-hs5", "spk-sonos-era100", "spk-marshall-acton3"], None),
    ("speakers", {"usage": "portable", "budget": "no_limit"}, {"budget": False}, 3, ["spk-jbl-charge5", "spk-bose-soundlink-flex", "spk-jbl-flip6"], None),
    ("tablets", {"usage": "drawing", "budget": "no_limit"}, {"budget": False}, 10, ["tab-ipad-pro-m4-11", "tab-galaxy-s9", "tab-surface-pro11", "tab-oneplus-pad2"], None),
    ("gaming", {"usage": "competitive", "budget": "no_limit"}, {"budget": False}, 10, ["gam-steamdeck-oled", "gam-elgato-streamdeck", "gam-razer-wolverine-v3", "gam-elgato-hd60x"], None),
]
