# TechWisee — Intelligent Electronics Discovery & Advisory Platform

TechWisee is an interactive electronics advisory web application built with **Python (Flask, Pandas, NumPy, Scikit-learn)** and a modular **HTML / CSS / ES6 JavaScript** frontend.

It helps buyers translate real-world usage, room/carry conditions, and strict budget boundaries into ranked product shortlists and side-by-side comparisons.

## Key Features

- **12 Electronics Categories**: Laptops, Smartphones, Televisions, Monitors, Cameras, Headphones & Earbuds, Microphones, Keyboards, Computer Mice, Speakers, Tablets, and Gaming Accessories (`126` curated demonstration products).
- **Conversational Adaptive Questionnaire**: One question at a time, keyboard navigation (`1–9`, `Enter`), optional skips, contextual consultant insights, and explicit **Mandatory vs. Preference** toggles.
- **Python Recommendation Engine (`backend/engine/recommender.py`)**:
  - Strictly enforces mandatory constraints (such as max budget or minimum RAM) via **Pandas** boolean filtering before any scoring occurs.
  - Normalizes category-specific numeric features with **Scikit-learn `MinMaxScaler`**.
  - Scores candidates using configurable category-specific weights combined with **Scikit-learn `cosine_similarity`**.
  - Provides diagnostic constraint-relaxation feedback whenever zero products match all strict rules.
- **Side-by-Side Comparison (`backend/engine/comparator.py`)**: Category-specific spec comparison with meaningful difference highlighting, pros/cons, and a personalized final verdict.
- **Editable Tech Profile (`backend/engine/profiler.py`)**: Synthesizes a persona summary separating strict rules from soft priorities.
- **Light Editorial & Dark Lab Themes**: Persisted automatically in `localStorage` along with comparison shortlists.
- **Build My Setup (Preview)**: Future-ready multi-device budget allocation preview.

## Project Structure

```text
techwise/
├── app.py                        # Flask server & REST API endpoints
├── requirements.txt              # Python dependencies
├── backend/
│   ├── categories/registry.py    # Category schemas, adaptive questionnaires, weights
│   ├── data/
│   │   ├── catalog.py            # Illustrative demonstration catalog (126 unverified demo products)
│   │   ├── price_history.py      # Illustrative 12-month demo price curves (with variant-conflict quarantine)
│   │   └── price_radar.py        # Illustrative demo retailer listings (with variant-conflict quarantine)
│   └── engine/
│       ├── profiler.py           # User Tech Profile generator
│       ├── recommender.py        # Pandas + NumPy + Scikit-learn recommendation engine
│       └── comparator.py         # Side-by-side comparison & personalized verdict engine
├── templates/index.html          # SPA entry shell
├── static/
│   ├── css/styles.css            # Design system & responsive layouts
│   ├── images/                   # Studio product & category visuals
│   └── js/
│       ├── app.js                # Router, state actions, modal & compare dock
│       ├── api.js                # JSON API client
│       ├── icons.js              # Offline Lucide SVG icon library
│       ├── state.js              # Persistent client state
│       └── pages/                # Landing, Categories, Questionnaire, Profile, Results, Compare, Setup
└── tests/
    └── test_engine.py            # Automated unit & API integration tests
```

## Running Locally

1. Ensure Python 3.10+ is installed, along with the packages in `requirements.txt`:
   ```bash
   pip install -r requirements.txt
   ```
2. Run the application:
   ```bash
   python app.py
   ```
3. Open your browser to `http://127.0.0.1:5000`.

## Running Tests

```bash
python tests/test_engine.py -v
```

> **Transparency Note**: All catalogue products, specifications, reference prices (`demo_reference` / `importer_estimate`), historical monthly price series, illustrative ratings, and retailer Price Radar offers are **unverified illustrative demonstration data** (`is_demo: true`, `data_origin: "demo"`, placeholder `example.com` URLs). Nothing in the built-in demonstration dataset is claimed to be independently verified live retail or manufacturer-audited data. The recommendation engine uses transparent rule-configured category weights plus cosine similarity rather than a trained machine learning model.
