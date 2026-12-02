# Data sources, snapshots and redistribution boundaries

The repository contains **no raw incident record collections, charging-session measurements, multi-gigabyte OSM extracts, routing SQLite databases or live charging-service records**. Obtain inputs independently, preserve provider attribution and verify the exact source release, collection date, usage terms and SHA256 hashes. Several analytic steps require original historical snapshots that may have changed since acquisition.

| Source family | Public provider or entry point | Scientific role / caution |
|---|---|---|
| London incident/mobilisation | [London Fire Brigade data](https://data.london.gov.uk/) | 2025 historical dispatch demand, not emergency-EV telemetry |
| Seattle Fire 911 calls | [Seattle Open Data, kzjm-xkqj](https://data.seattle.gov/resource/kzjm-xkqj) | Fixed pilot based on dispatch records; station origin may be modelled |
| San Francisco Fire/EMS | [SF Open Data, nuek-vuh3](https://data.sfgov.org/d/nuek-vuh3) | Selected 2025 dispatch geometries, not fleet-wide electric success rate |
| Berlin fire service aggregates | [Berliner Feuerwehr open data](https://github.com/Berliner-Feuerwehr/BF-Open-Data) | Aggregated incident activity, not event-level vehicle outcomes |
| London charging-location records | [Transport for London](https://api.tfl.gov.uk/) | 2026 location/capacity proxies, not verified live service |
| US DC charger inventories | [Alternative Fuels Data Center](https://afdc.energy.gov/) | 2026 geospatial snapshots; registered sources are not necessarily available |
| Berlin registered charging points | [Bundesnetzagentur](https://www.bundesnetzagentur.de/DE/Fachthemen/ElektrizitaetundGas/E-Mobilitaet/start.html) | Registry-level fast-charge locations, not live connector operation |
| Measured DC charging station | [EPFL Level-3 charging dataset](https://github.com/DESL-EPFL/Level-3-EV-charging-dataset) | Independent AC-input charging-power sessions |
| Measured LF/HF charging | KIT dataset; exact local acquisition metadata under `data/raw/energy/kit/` on the research server | Independent measured AC data; validate individual dataset terms |
| Directed road networks | [OpenStreetMap](https://www.openstreetmap.org/copyright) | OSM-derived graph geometry; attribution and ODbL obligations apply where relevant |
