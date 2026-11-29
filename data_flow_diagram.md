## Data Flow Diagram

```text
[ RAW SOURCES ] (from sources.yml)
       │
       ├── bigquery-public-data.london_bicycles.cycle_hire ─────────┐
       │                                                            │
       └── bigquery-public-data.london_bicycles.cycle_stations ──┐  │
                                                                 │  │
                                                                 │  │
[ STAGING LAYER ] (Materialized as VIEWS by default)             ▼  ▼ 
                                         ┌────────────────────────────────────┐
                                         │ models/staging/stg_hires.sql       │
                                         │                                    │
 [ Seed/Reference ] ──────────────────>  │ - Pulls cycle_hire (Main)          │
   missing_fix                           │ - Pulls cycle_stations (Check)     │
                                         │ - Fixes bad names/durations        │
                                         │                                    │
                                         └──────────────┬─────────────────────┘
                                                        │
                                                        │    (Tested by staging/schema.yml)
                                                        ▼
[ STAR SCHEMA LAYER ] (Core Entities)    ┌─────────────────────────────────────┐
                                         │ models/star/fact_hires.sql          │
                                         │                                     │
                                         │ - Materialized as TABLE             │
                                         │ - Selects clean cols from stg_hires │
                                         └──────────────┬──────────────────────┘
                                                        │
                                                        │
                                         ┌──────────────┴──────────────────────┐
                                         │ models/star/dim_stations.sql        │
                                         │                                     │
                                         │ - Pulls direct from raw             │
                                         │   cycle_stations source             │
                                         │ - Materialized as VIEW              │
                                         └──────────────┬──────────────────────┘
                                                        │
                                                        │ (Both tested by star/schema.yml)
                                                        ▼
[ MARTS / REPORTING LAYER ]              ┌────────────────────────────────────┐
                                         │ models/marts/monthly_hires.sql     │
                                         │                                    │
                                         │ - Materialized as TABLE            │
                                         │ - Aggregates fact_hires            │
                                         │ - Groups by Year, Month,           │
                                         │   Start/End Station                │
                                         └────────────────────────────────────┘
