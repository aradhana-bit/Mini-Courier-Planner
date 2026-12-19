# Courierly Dashboard

A responsive browser-based operations dashboard concept for the Mini-Courier-Planner DAA project.

## Run locally

No build step or package installation is required.

1. Open the repository folder.
2. Open `web/index.html` in a modern browser.

Alternatively, from the repository root run:

```bash
python -m http.server 8000
```

Then visit `http://localhost:8000/web/`.

## Included screens

- Overview: operational metrics, illustrative route preview, activity breakdown and priority parcels.
- Parcels: searchable and filterable parcel list with an add-parcel form.
- Route planner: vehicle capacity input and sample route planning interaction.
- Analytics: illustrative delivery performance metrics and weekly chart.

## Important implementation note

This is the first UI prototype. Its parcel management interactions run in browser memory and reset on refresh. The route-planning button demonstrates capacity-based parcel selection using sample UI data; it does not yet call the Python Dijkstra or knapsack implementation. The map is an illustrative visual, not a live map. Backend integration, persistent storage, and live route computation are planned follow-up work.
