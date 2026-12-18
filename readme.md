# London Bikes Analysis

## 1. London Bikes Dashboard

This browser-based dashboard analyses London Bikes' bicycle hires, providing metrics related to station over/under-utilisation, missing bicycles, hiring frequency and hiring timing. GCS-hosted data is fed into a dbt-Bigquery pipeline and Streamlit/Plotly dashboard.

### Requirements 

1. Set up GCS Application Default Credentials
    ```
    gcloud auth application-default login
    ```  
       
2. A Google Cloud project with the BigQuery API enabled; input your project ID in .env and dbt_bikes/profile.yml.

3. Use the `bike` Conda environment (env_dbt.yml) for dbt and notebooks. For the dashboard, use the `bike2` Conda environment (env_st.yml).

### Features

Key metrics and analyses are summarised over five dashboard views:

| **Page**                          | **Content**                            |
|-----------------------------------|----------------------------------------|
| Executive Summary                 | Baseline and peak activity; most/least active stations |
| Network & Demand                  | Geographical map; hourly and monthly trends |
| Peak-Hour Rebalancing             | Identifying bike and dock shortages |
| Lowest-Demand Stations            | Identifying stations for downsizing |
| Data Quality & Risk: Missing Bikes| Metrics and analysis regarding unreturned bikes |

### Data Pipeline

```
Google Cloud Storage
→ BigQuery (raw tables: cycle_hires, cycle_stations)
    → dbt_bikes/seeds/  (source: missing_fix.csv)
    → dbt_bikes/models/ (models)
        staging/        (stg_hires, stg_stations)
        star/           (fact_hires, dim_stations)
        marts/          (monthly and hourly summaries, hourly bike and dock capacity at stations)
```

<img src="https://github.com/hyperverbose/SCTP-DSAI_Project_2/blob/main/docs/pipeline_overview.png">

### Additional Documentation

Supporting information is provided in /docs
- Presentation slides 
- Notebooks detailing the EDA/Data Cleaning and Missing Bikes investigations
- Data flow diagram

## 2. Orchestration 

Includes a Dagster-based pipeline schuduler: everyday at midnight, re-generate all tables from raw data in GCS, and run data quality tests using dbt, dbt-utils and dbt-expectations.

### Requirements 

1. A Google Cloud project with the BigQuery API enabled; input your project ID in .env and dbt_bikes/profile.yml.

2. A keyfile .json for the same GCS project; input the full path in dbt_bikes/profile.yml. 

3. Create and activate the `bike-dagster` Conda environment (env_dag.yml).

4. Activate the Dagster webserver:
    ```
    cd dagster_bikes
    dagster dev
    ```

### Data Tests

```
→ models/sources.yml        (raw tables: unique, non-null IDs, non-null station names)
→ models/staging/schema.yml (stg_hires: unique, non-null IDs, non-null station names)
→ models/star/schema.yml    (fact_hires: unique, non-null IDs, non-null station names, duration >0s;
                             dim_stations: unique, non-null IDs and names)
```


