import math
import os
import pydeck as pdk
import streamlit as st
import altair as alt
import importlib
import pandas as pd


def load_dotenv():
    """Load simple KEY=VALUE entries from .env without external dependencies."""
    env_path = os.path.join(os.path.dirname(__file__), ".env")
    if not os.path.isfile(env_path):
        env_path = os.path.join(os.getcwd(), ".env")
    if not os.path.isfile(env_path):
        return

    with open(env_path, encoding="utf-8") as env_file:
        for raw_line in env_file:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip("'\"")
            os.environ.setdefault(key, value)


try:
    go = importlib.import_module("plotly.graph_objects")
    make_subplots = importlib.import_module("plotly.subplots").make_subplots
except ModuleNotFoundError:
    go = None
    make_subplots = None

from google.cloud import bigquery

load_dotenv()

PROJECT = os.getenv("GCP_PROJECT_ID")
DATASET = "dbt_bikes"


# ==============================================================================
# 2. UI HELPERS & BIGQUERY CLIENT
# ==============================================================================


def show_key_finding(message):
    with st.container(border=True):
        st.markdown(message)


@st.cache_resource
def get_client():
    return bigquery.Client(project=PROJECT, location="EU")


def run_query(query: str) -> pd.DataFrame:
    client = get_client()
    query_job = client.query(query)
    results = query_job.result()
    return results.to_dataframe()


# ==============================================================================
# 3. CORE STATION, ROUTE & KPI QUERIES
# ==============================================================================
# 3a. Station Metadata & Year Selectors (load_stations, load_years)

@st.cache_data(ttl=3600)
def load_stations():
    sql = f"""
    select
      name as station_name,
      latitude,
      longitude
    from `{PROJECT}.{DATASET}.dim_stations`
    """
    return get_client().query(sql).to_dataframe()


@st.cache_data(ttl=3600)
def load_years():
    sql = f"""
    select distinct year
    from `{PROJECT}.{DATASET}.monthly_hires`
    order by year
    """
    return get_client().query(sql).to_dataframe()

# 3b. Route & Network Flow Queries (load_routes, load_year_kpis, load_station_flows)
@st.cache_data(ttl=3600)
def load_routes(year, top_n):
    sql = f"""
    select
      h.start_station_name,
      h.end_station_name,
      sum(h.hire_count) as journeys,
      safe_divide(
        sum(h.hire_count * h.average_duration),
        sum(h.hire_count)
      ) as avg_duration_s
    from `{PROJECT}.{DATASET}.monthly_hires` as h
    where h.year = @year
    group by 1, 2
    order by journeys desc
    limit @top_n
    """
    cfg = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("year", "INT64", year),
        bigquery.ScalarQueryParameter("top_n", "INT64", top_n),
    ])
    return get_client().query(sql, job_config=cfg).to_dataframe()


@st.cache_data(ttl=3600)
def load_year_kpis(year):
    sql = f"""
    WITH selected_hires AS (
      SELECT duration
      FROM `{PROJECT}.{DATASET}.fact_hires`
      WHERE EXTRACT(YEAR FROM start_date) = @year
    ),
    journey_totals AS (
      SELECT
        COUNT(*) AS total_journeys,
        AVG(duration) AS average_duration_s,
        MIN(duration) AS minimum_duration_s,
        MAX(duration) AS maximum_duration_s
      FROM selected_hires
    ),
    median_duration AS (
      SELECT PERCENTILE_CONT(duration, 0.5) OVER () AS median_duration_s
      FROM selected_hires
      WHERE duration IS NOT NULL
      QUALIFY ROW_NUMBER() OVER () = 1
    )
    SELECT
      journey_totals.total_journeys,
      journey_totals.average_duration_s,
      journey_totals.minimum_duration_s,
      journey_totals.maximum_duration_s,
      median_duration.median_duration_s
    FROM journey_totals
    LEFT JOIN median_duration ON TRUE
    """
    cfg = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("year", "INT64", year),
    ])
    return get_client().query(sql, job_config=cfg).to_dataframe()


@st.cache_data(ttl=3600)
def load_station_flows(year):
    sql = f"""
    with selected_hires as (
      select start_station_name, end_station_name, hire_count
      from `{PROJECT}.{DATASET}.monthly_hires`
      where year = @year
        and start_station_name != end_station_name
    ),
    station_flow_rows as (
      select
        start_station_name as station_name,
        sum(hire_count) as from_journeys,
        0 as to_journeys
      from selected_hires
      group by 1

      union all

      select
        end_station_name as station_name,
        0 as from_journeys,
        sum(hire_count) as to_journeys
      from selected_hires
      group by 1
    )
    select
      station_name,
      sum(from_journeys) as from_journeys,
      sum(to_journeys) as to_journeys
    from station_flow_rows
    group by 1
    """
    cfg = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("year", "INT64", year),
    ])
    return get_client().query(sql, job_config=cfg).to_dataframe()


# ==============================================================================
# 4. NETWORK HOURLY DEMAND & CHART HELPER
# ==============================================================================
# 4a. Hourly Demand Query (load_hourly_demand)

@st.cache_data(ttl=3600, show_spinner=False)
def load_hourly_demand(selected_year: int) -> pd.DataFrame:

    query = f"""
        SELECT
            period,
            day_type,
            london_hour,
            avg_hourly_rides

        FROM `{PROJECT}.{DATASET}.hourly_demand`

        WHERE period IN (
            CAST({int(selected_year)} AS STRING),
            '2017–2022 Avg'
        )

        ORDER BY
            period,
            day_type,
            london_hour
    """

    return run_query(query)

# 4b. Hourly Demand Chart Renderer (render_hourly_demand)

def render_hourly_demand(selected_year: int = 2022):
    st.markdown("#### Weekday commuter peaks vs. weekend leisure demand")
    df_hourly = load_hourly_demand(selected_year)

    rush_bands = (
        alt.Chart(
            alt.Data(values=[
                {"start": 7.5, "end": 9.5, "label": "AM Rush"},
                {"start": 16.5, "end": 18.5, "label": "PM Rush"},
            ])
        )
        .mark_rect(opacity=0.1, color="#E32017")
        .encode(x="start:Q", x2="end:Q")
    )

    hourly_line = (
        alt.Chart(df_hourly)
        .mark_line(point=True, strokeWidth=3)
        .encode(
            x=alt.X(
                "london_hour:Q",
                title="Hour of day (London local time)",
                scale=alt.Scale(domain=[0, 23]),
            ),
            y=alt.Y("avg_hourly_rides:Q", title="Average network rides / hour"),
            color=alt.Color(
                "day_type:N",
                title="Day type",
                scale=alt.Scale(
                    domain=["Weekday", "Weekend"],
                    range=["#E32017", "#1C3F94"],
                ),
            ),
            strokeDash=alt.StrokeDash(
                "period:N",
                title="Period",
                scale=alt.Scale(
                    domain=[str(selected_year), "2017–2022 Avg"],
                    range=[[1, 0], [5, 5]],
                ),
            ),
            tooltip=[
                alt.Tooltip("period:N", title="Period"),
                alt.Tooltip("day_type:N", title="Day type"),
                alt.Tooltip("london_hour:Q", title="Hour (0–23)"),
                alt.Tooltip("avg_hourly_rides:Q", title="Avg rides / hr", format=","),
            ],
        )
    )

    st.altair_chart(
        (rush_bands + hourly_line).properties(height=360),
        use_container_width=True,
    )
    show_key_finding(
        "**Key finding:** Weekday demand spikes sharply at **08:00** and **17:00**, "
        "proving overnight van rebalancing alone cannot prevent peak-hour dock depletion."
    )

# 4c. Monthly Station Duration Chart Renderer (render_monthly_station_duration)
@st.cache_data(ttl=3600)
def load_monthly_station_duration() -> pd.DataFrame:
    sql = f"""
    SELECT
        FORMAT_DATE('%Y-%m', DATE(h.start_date)) AS month,
        active_station.id AS start_station_id,
        active_station.name AS start_station_name,
        COUNT(*) AS ride_count,
        ROUND(SUM(h.duration) / 60, 2) AS total_duration_minutes
    FROM `{PROJECT}.{DATASET}.stg_hires` AS h
    INNER JOIN `{PROJECT}.{DATASET}.dim_stations` AS active_station
      ON REGEXP_REPLACE(
          REGEXP_REPLACE(TRIM(active_station.name), r'\\s+', ' '),
          r'\\s+,',
          ','
      ) = h.start_station_name
    WHERE h.start_date IS NOT NULL
      AND h.bike_id IS NOT NULL
      AND h.end_station_id IS NOT NULL
      AND LOWER(TRIM(h.end_station_name)) != 'unreturned'
      AND DATE(h.start_date) >= DATE '2017-01-01'
      AND DATE(h.start_date) < DATE '2023-01-01'
    GROUP BY month, start_station_id, start_station_name
    ORDER BY month, total_duration_minutes DESC
    """
    return get_client().query(sql).to_dataframe()


@st.cache_data(ttl=3600)
def load_monthly_station_rentals() -> pd.DataFrame:
    sql = f"""
    SELECT
        FORMAT_DATE('%Y-%m', DATE(h.start_date)) AS month,
        active_station.id AS start_station_id,
        active_station.name AS start_station_name,
        COUNT(*) AS rental_count
    FROM `{PROJECT}.{DATASET}.stg_hires` AS h
    INNER JOIN `{PROJECT}.{DATASET}.dim_stations` AS active_station
      ON REGEXP_REPLACE(
          REGEXP_REPLACE(TRIM(active_station.name), r'\\s+', ' '),
          r'\\s+,',
          ','
      ) = h.start_station_name
    WHERE h.start_date IS NOT NULL
      AND h.bike_id IS NOT NULL
      AND h.end_station_id IS NOT NULL
      AND LOWER(TRIM(h.end_station_name)) != 'unreturned'
      AND DATE(h.start_date) >= DATE '2017-01-01'
      AND DATE(h.start_date) < DATE '2023-01-01'
    GROUP BY month, start_station_id, start_station_name
    ORDER BY month, start_station_name
    """
    return get_client().query(sql).to_dataframe()


def _label_monthly_stations(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["station"] = (
        df["start_station_name"].fillna("Unknown")
        + " ("
        + df["start_station_id"].astype("Int64").astype(str)
        + ")"
    )
    return df


def _top_monthly_stations(
    df: pd.DataFrame,
    count_column: str,
    top_n: int = 20,
) -> pd.DataFrame:
    df = _label_monthly_stations(df)
    top_stations = (
        df.groupby("station")[count_column]
        .sum()
        .nlargest(top_n)
        .index
        .tolist()
    )
    return df[df["station"].isin(top_stations)]


# ==============================================================================
# 5. LOW-UTILIZATION STATIONS (BOTTOM 40 ANALYSIS)
# ==============================================================================
# 5a. Bottom 40 Ranking & Dock Turnover Query (load_bottom_40_stations)

@st.cache_data(ttl=3600)
def load_bottom_40_stations():
    sql = f"""
    WITH net AS (
        SELECT DATE(start_date) AS day,
               DATE_TRUNC(DATE(start_date), MONTH) AS month
        FROM `{PROJECT}.{DATASET}.fact_hires`
        WHERE start_date >= TIMESTAMP '2017-01-01'
          AND start_date < TIMESTAMP '2023-01-01'
        GROUP BY 1, 2
        HAVING COUNT(*) >= 5000
    ),
    st_dep AS (
        SELECT
            start_station_name AS station_name,
            DATE(start_date) AS day,
            DATE_TRUNC(DATE(start_date), MONTH) AS month,
            COUNT(*) AS rides,
            SUM(duration) AS total_duration_sec
        FROM `{PROJECT}.{DATASET}.fact_hires`
        WHERE start_date >= TIMESTAMP '2017-01-01'
          AND start_date < TIMESTAMP '2023-01-01'
          AND start_station_name IS NOT NULL
          AND start_station_name != 'Closed Station'
        GROUP BY 1, 2, 3
    ),
    st_arr AS (
        SELECT
            end_station_name AS station_name,
            DATE(end_date) AS day,
            DATE_TRUNC(DATE(end_date), MONTH) AS month,
            COUNT(*) AS rides
        FROM `{PROJECT}.{DATASET}.fact_hires`
        WHERE start_date >= TIMESTAMP '2017-01-01'
          AND start_date < TIMESTAMP '2023-01-01'
          AND end_station_name IS NOT NULL
          AND end_station_name NOT IN ('Closed Station', 'Unreturned')
          AND end_date IS NOT NULL
        GROUP BY 1, 2, 3
    ),
    all_st AS (
        SELECT station_name, day, month FROM st_dep
        UNION DISTINCT
        SELECT station_name, day, month FROM st_arr
    ),
    span AS (
        SELECT station_name, MIN(day) AS first_day, MAX(day) AS last_day
        FROM all_st
        GROUP BY 1
    ),
    active_months AS (
        SELECT DISTINCT station_name, month
        FROM all_st
    ),
    open_days AS (
        SELECT am.station_name, COUNT(n.day) AS open_days_clean
        FROM active_months am
        JOIN span sp USING (station_name)
        JOIN net n
          ON am.month = n.month
         AND n.day BETWEEN sp.first_day AND sp.last_day
        GROUP BY 1
    ),
    agg_dep AS (
        SELECT
            d.station_name,
            SUM(d.rides) AS dep_total_rides,
            SUM(d.total_duration_sec) AS dep_total_duration_sec,
            COUNT(d.day) AS dep_days_with_rides,
            SUM(IF(d.day >= DATE '2022-01-01', d.rides, 0)) AS dep_rides_last_12m,
            COUNT(IF(d.day >= DATE '2022-01-01', d.day, NULL)) AS dep_active_days_last_12m
        FROM st_dep d
        JOIN net n ON d.day = n.day
        GROUP BY 1
    ),
    agg_arr AS (
        SELECT
            a.station_name,
            SUM(a.rides) AS arr_total_rides,
            COUNT(a.day) AS arr_days_with_rides,
            SUM(IF(a.day >= DATE '2022-01-01', a.rides, 0)) AS arr_rides_last_12m,
            COUNT(IF(a.day >= DATE '2022-01-01', a.day, NULL)) AS arr_active_days_last_12m
        FROM st_arr a
        JOIN net n ON a.day = n.day
        GROUP BY 1
    )
    SELECT
        d.station_name,
        d.dep_total_rides AS total_rides,
        o.open_days_clean AS open_days,
        d.dep_days_with_rides AS days_with_rides,
        ROUND(SAFE_DIVIDE(d.dep_days_with_rides, o.open_days_clean), 3) AS share_days_with_rides,
        ROUND(SAFE_DIVIDE(d.dep_total_rides, o.open_days_clean), 1) AS avg_rides_per_day,
        ROUND(SAFE_DIVIDE(d.dep_total_rides, d.dep_days_with_rides), 1) AS avg_rides_per_active_day,
        ROUND(SAFE_DIVIDE(d.dep_rides_last_12m, d.dep_active_days_last_12m), 1) AS past_12m_avg_rides_per_active_day,
        ROUND(SAFE_DIVIDE(
            SAFE_DIVIDE(d.dep_rides_last_12m, d.dep_active_days_last_12m)
            - SAFE_DIVIDE(d.dep_total_rides, d.dep_days_with_rides),
            SAFE_DIVIDE(d.dep_total_rides, d.dep_days_with_rides)
        ) * 100, 1) AS growth_pct,
        ROUND(SAFE_DIVIDE(d.dep_total_duration_sec, d.dep_total_rides) / 60, 1) AS avg_duration_min,
        ROUND(SAFE_DIVIDE(a.arr_total_rides, a.arr_days_with_rides), 1) AS arr_avg_rides_per_active_day,
        ROUND(SAFE_DIVIDE(a.arr_rides_last_12m, a.arr_active_days_last_12m), 1) AS arr_past_12m_avg_rides_per_active_day,
        ROUND(SAFE_DIVIDE(
            SAFE_DIVIDE(d.dep_rides_last_12m, d.dep_active_days_last_12m),
            SAFE_DIVIDE(a.arr_rides_last_12m, a.arr_active_days_last_12m)
        ), 2) AS dep_arr_ratio,
        ds.docks_count AS dock_count,
        ROUND(SAFE_DIVIDE(
            SAFE_DIVIDE(d.dep_total_rides, d.dep_days_with_rides),
            ds.docks_count
        ), 2) AS dep_rides_per_dock,
        ROUND(SAFE_DIVIDE(
            SAFE_DIVIDE(a.arr_total_rides, a.arr_days_with_rides),
            ds.docks_count
        ), 2) AS arr_rides_per_dock
    FROM agg_dep d
    JOIN open_days o USING (station_name)
    LEFT JOIN agg_arr a USING (station_name)
    LEFT JOIN `{PROJECT}.{DATASET}.dim_stations` ds ON d.station_name = ds.name
    WHERE o.open_days_clean >= 365
    ORDER BY avg_rides_per_active_day ASC, share_days_with_rides ASC
    LIMIT 40
    """
    return get_client().query(sql).to_dataframe()

# 5b. Hourly Profile Query for Low-Demand Stations (load_low_rides_hourly_profiles)

@st.cache_data(ttl=3600)
def load_low_rides_hourly_profiles(station_names):
    sql = f"""
    WITH net AS (
        SELECT DATE(start_date) AS day
        FROM `{PROJECT}.{DATASET}.fact_hires`
        WHERE start_date >= TIMESTAMP '2022-01-01'
          AND start_date < TIMESTAMP '2023-01-01'
        GROUP BY 1
        HAVING COUNT(*) >= 5000
    ),
    dep AS (
        SELECT
            h.start_station_name AS station_name,
            EXTRACT(HOUR FROM h.start_date) AS hour,
            COUNT(*) AS dep_total
        FROM `{PROJECT}.{DATASET}.fact_hires` h
        JOIN net n ON DATE(h.start_date) = n.day
        WHERE h.start_date >= TIMESTAMP '2022-01-01'
          AND h.start_date < TIMESTAMP '2023-01-01'
          AND h.start_station_name IN UNNEST(@station_names)
        GROUP BY 1, 2
    ),
    arr AS (
        SELECT
            h.end_station_name AS station_name,
            EXTRACT(HOUR FROM h.end_date) AS hour,
            COUNT(*) AS arr_total
        FROM `{PROJECT}.{DATASET}.fact_hires` h
        JOIN net n ON DATE(h.end_date) = n.day
        WHERE h.start_date >= TIMESTAMP '2022-01-01'
          AND h.start_date < TIMESTAMP '2023-01-01'
          AND h.end_station_name IN UNNEST(@station_names)
          AND h.end_station_name NOT IN ('Closed Station', 'Unreturned')
          AND h.end_date IS NOT NULL
        GROUP BY 1, 2
    ),
    active_days AS (
        SELECT station_name, COUNT(DISTINCT day) AS active_days
        FROM (
            SELECT h.start_station_name AS station_name, DATE(h.start_date) AS day
            FROM `{PROJECT}.{DATASET}.fact_hires` h
            JOIN net n ON DATE(h.start_date) = n.day
            WHERE h.start_date >= TIMESTAMP '2022-01-01'
              AND h.start_date < TIMESTAMP '2023-01-01'
              AND h.start_station_name IN UNNEST(@station_names)
        )
        GROUP BY 1
    )
    SELECT
        COALESCE(d.station_name, a.station_name) AS station_name,
        COALESCE(d.hour, a.hour) AS hour,
        ROUND(SAFE_DIVIDE(COALESCE(d.dep_total, 0), ad.active_days), 2) AS avg_dep,
        ROUND(SAFE_DIVIDE(COALESCE(a.arr_total, 0), ad.active_days), 2) AS avg_arr
    FROM dep d
    FULL OUTER JOIN arr a
      ON d.station_name = a.station_name
     AND d.hour = a.hour
    JOIN active_days ad
      ON COALESCE(d.station_name, a.station_name) = ad.station_name
    """
    job_config = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ArrayQueryParameter("station_names", "STRING", station_names)
        ]
    )
    return get_client().query(sql, job_config=job_config).to_dataframe()

# 5c. Weekday vs. Weekend Period Profile Query (load_low_rides_period_profiles)

@st.cache_data(ttl=3600)
def load_low_rides_period_profiles(bottom_station_names):
    if not bottom_station_names:
        return None
    station_names = [
        name for name in bottom_station_names
        if isinstance(name, str) and name
    ]
    sql = f"""
    WITH net AS (
        SELECT DATE(start_date) AS day
        FROM `{PROJECT}.{DATASET}.fact_hires`
        WHERE start_date >= TIMESTAMP '2022-01-01'
          AND start_date < TIMESTAMP '2023-01-01'
        GROUP BY 1
        HAVING COUNT(*) >= 5000
    ),
    filtered AS (
        SELECT
            h.start_station_name AS station_name,
            DATE(h.start_date) AS day,
            CASE
                WHEN EXTRACT(DAYOFWEEK FROM h.start_date) IN (1, 7) THEN 'Weekend'
                ELSE 'Weekday'
            END AS period,
            EXTRACT(HOUR FROM h.start_date) AS hour,
            1 AS departures,
            0 AS arrivals
        FROM `{PROJECT}.{DATASET}.fact_hires` h
        JOIN net n ON DATE(h.start_date) = n.day
        WHERE h.start_date >= TIMESTAMP '2022-01-01'
          AND h.start_date < TIMESTAMP '2023-01-01'
          AND h.start_station_name IN UNNEST(@station_names)
        UNION ALL
        SELECT
            h.end_station_name AS station_name,
            DATE(h.end_date) AS day,
            CASE
                WHEN EXTRACT(DAYOFWEEK FROM h.end_date) IN (1, 7) THEN 'Weekend'
                ELSE 'Weekday'
            END AS period,
            EXTRACT(HOUR FROM h.end_date) AS hour,
            0 AS departures,
            1 AS arrivals
        FROM `{PROJECT}.{DATASET}.fact_hires` h
        JOIN net n ON DATE(h.end_date) = n.day
        WHERE h.start_date >= TIMESTAMP '2022-01-01'
          AND h.start_date < TIMESTAMP '2023-01-01'
          AND h.end_station_name IN UNNEST(@station_names)
          AND h.end_station_name NOT IN ('Closed Station', 'Unreturned')
          AND h.end_date IS NOT NULL
    ),
    hourly_totals AS (
        SELECT
            station_name,
            day,
            period,
            hour,
            SUM(departures) AS departures,
            SUM(arrivals) AS arrivals
        FROM filtered
        GROUP BY 1, 2, 3, 4
    ),
    combined AS (
        SELECT station_name, day, hour, departures, arrivals, 'All Days' AS period_group
        FROM hourly_totals
        UNION ALL
        SELECT station_name, day, hour, departures, arrivals, period AS period_group
        FROM hourly_totals
    ),
    dock_count AS (
        SELECT name AS station_name, docks_count AS dock_count
        FROM `{PROJECT}.{DATASET}.dim_stations`
    )
    SELECT
        c.station_name,
        c.period_group AS period,
        ANY_VALUE(d.dock_count) AS dock_count,
        ROUND(SAFE_DIVIDE(SUM(c.departures), COUNT(DISTINCT c.day)), 1) AS dep_avg_daily,
        ROUND(SAFE_DIVIDE(SUM(c.arrivals), COUNT(DISTINCT c.day)), 1) AS arr_avg_daily,
        MAX(c.departures) AS dep_max_hourly,
        MAX(c.arrivals) AS arr_max_hourly
    FROM combined c
    LEFT JOIN dock_count d USING (station_name)
    GROUP BY c.station_name, c.period_group
    """
    cfg = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ArrayQueryParameter("station_names", "STRING", station_names)
        ]
    )
    return get_client().query(sql, job_config=cfg).to_dataframe()


# ==============================================================================
# 6. REBALANCING & 24-HOUR COMMUTER FLOW QUERIES
# ==============================================================================



@st.cache_data(ttl=3600)
def load_rebalancing_data(rush_window: str) -> pd.DataFrame:
    if rush_window == "Morning Rush (08:00–10:00)":
        mart_table = "weekday_morning_rebalancing"
        outflow_col = "avg_morning_net_outflow"
        pct_days_col = "pct_mornings_with_net_outflow"
        inflow_pct_select = "CAST(NULL AS FLOAT64)"
    else:
        mart_table = "weekday_evening_rebalancing"
        outflow_col = "avg_evening_net_outflow"
        pct_days_col = "pct_evenings_with_net_outflow"
        inflow_pct_select = "r.pct_evenings_with_net_inflow"

    sql = rf"""
    WITH clean_stations AS (
        SELECT
            name AS clean_name,
            ANY_VALUE(latitude) AS latitude,
            ANY_VALUE(longitude) AS longitude,
            ANY_VALUE(docks_count) AS dim_dock_count
        FROM `{PROJECT}.{DATASET}.dim_stations`
        GROUP BY name
    )

    SELECT
        r.station_name AS station,
        s.latitude,
        s.longitude,
        r.{outflow_col} AS avg_net_outflow,
        r.{pct_days_col} AS pct_days_imbalanced,
        {inflow_pct_select} AS pct_evenings_with_net_inflow,
        COALESCE(NULLIF(r.dock_count, 0), s.dim_dock_count) AS dock_count

    FROM `{PROJECT}.{DATASET}.{mart_table}` AS r

    INNER JOIN clean_stations AS s
        ON r.station_name = s.clean_name

    WHERE r.{outflow_col} IS NOT NULL

    ORDER BY ABS(r.{outflow_col}) DESC, r.station_name
    """

    df = get_client().query(sql).to_dataframe()

    # Standardize sign convention:
    # Arrivals - Departures
    # Negative = Deficit, Positive = Surplus
    df["avg_net_flow"] = (
        -df["avg_net_outflow"]
    ).round(0).astype(int)

    df["docks_count"] = df["dock_count"]

    # Compute percentage of dock capacity
    valid_docks = df["dock_count"].where(df["dock_count"] > 0)

    df["net_outflow_pct_of_capacity"] = (
        (df["avg_net_flow"] / valid_docks) * 100
    ).round(0)

    # Status
    df["status"] = df["avg_net_flow"].apply(
        lambda x: "Surplus (Overflowing)"
        if x > 0
        else "Deficit (Emptying)"
    )

    # Display labels
    df["dock_count_label"] = df["dock_count"].apply(
        lambda x: f"{int(x)}"
        if pd.notna(x) and x > 0
        else "N/A"
    )

    df["pct_cap_label"] = df["net_outflow_pct_of_capacity"].apply(
        lambda x: f"{int(x):+d}%"
        if pd.notna(x)
        else "N/A"
    )

    return df


@st.cache_data(ttl=3600)
def load_morning_rebalancing() -> pd.DataFrame:
    """Backward-compatible helper for Morning Rush KPI cards."""
    return load_rebalancing_data("Morning Rush (08:00–10:00)")


@st.cache_data(ttl=3600)
def load_evening_rebalancing() -> pd.DataFrame:
    """Backward-compatible helper for Evening Rush KPI cards."""
    return load_rebalancing_data("Evening Rush (17:00–19:00)")


@st.cache_data(ttl=3600)
def load_24h_weekday_profile(station_names: list[str]) -> pd.DataFrame:
    sql = f"""
    WITH hourly AS (
        SELECT station_name, london_date, london_hour, departures, arrivals
        FROM `{PROJECT}.{DATASET}.station_hourly_flows`
        WHERE station_name IN UNNEST(@station_names)
    ),
    station_periods AS (
        SELECT
            station_name,
            MIN(london_date) AS first_date,
            MAX(london_date) AS last_date
        FROM hourly
        GROUP BY station_name
    ),
    all_weekdays AS (
        SELECT DISTINCT london_date
        FROM `{PROJECT}.{DATASET}.station_hourly_flows`
        WHERE EXTRACT(DAYOFWEEK FROM london_date) BETWEEN 2 AND 6
    ),
    station_weekdays AS (
        SELECT
            p.station_name,
            d.london_date
        FROM station_periods AS p
        INNER JOIN all_weekdays AS d
            ON d.london_date BETWEEN p.first_date AND p.last_date
    )
    SELECT
        sw.station_name AS station,
        hr AS london_hour,
        SAFE_DIVIDE(SUM(COALESCE(h.departures, 0)), COUNT(DISTINCT sw.london_date)) AS avg_departures,
        SAFE_DIVIDE(SUM(COALESCE(h.arrivals, 0)), COUNT(DISTINCT sw.london_date)) AS avg_arrivals,
        SAFE_DIVIDE(
            SUM(COALESCE(h.arrivals, 0) - COALESCE(h.departures, 0)),
            COUNT(DISTINCT sw.london_date)
        ) AS avg_net_flow
    FROM station_weekdays AS sw
    CROSS JOIN UNNEST(GENERATE_ARRAY(0, 23)) AS hr
    LEFT JOIN hourly AS h
        ON h.station_name = sw.station_name
       AND h.london_date = sw.london_date
       AND h.london_hour = hr
    GROUP BY sw.station_name, hr
    ORDER BY sw.station_name, hr
    """
    job_config = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ArrayQueryParameter("station_names", "STRING", station_names)
        ]
    )
    return get_client().query(sql, job_config=job_config).to_dataframe()


def render_rebalancing():
    
    st.header("Peak-Hour Rebalancing & Dock Bottlenecks (2021–2022)")

    st.caption("Measures directional imbalance—high-traffic commuter hubs where bikes pile up or empty out during rush hours, requiring van redistribution.")

    tab_am, tab_pm = st.tabs(
        ["Morning Rush (08:00–10:00)", "Evening Rush (17:00–19:00)"]
    )

    def _render_rush_tab(rush_window: str, key_prefix: str):
        flow_focus = st.segmented_control(
            "Bottleneck View",
            options=[
                "Emptying Only (Deficit)",
                "Overflowing Only (Surplus)",
                "Both (Deficit & Surplus)",
            ],
            default="Emptying Only (Deficit)",
            key=f"{key_prefix}_flow_focus_v2",
        )

        rebal_df = load_rebalancing_data(rush_window).copy()
        # Convert avg_net_outflow (Departures - Arrivals) to avg_net_flow (Arrivals - Departures)
        rebal_df["avg_net_flow"] = -rebal_df["avg_net_outflow"]


        # ======================================================================
        # TOP ROW: Top 5/10 Horizontal Bar Chart
        # ======================================================================

        chart_limit = st.radio(
            "Stations to Display",
            options=[5, 10],
            index=0,
            horizontal=True,
            format_func=lambda x: f"Top {x}",
            key=f"{key_prefix}_bottleneck_chart_limit",
        )

        st.subheader(f"Top {chart_limit} Bottleneck Stations (Avg Net Flow)")

        if flow_focus == "Emptying Only (Deficit)":
            # Show all Top 5 / Top 10 deficit stations
            bar_df = rebal_df.nsmallest(
                chart_limit, "avg_net_flow"
            ).copy()

        elif flow_focus == "Overflowing Only (Surplus)":
            # Show all Top 5 / Top 10 surplus stations
            bar_df = rebal_df.nlargest(
                chart_limit, "avg_net_flow"
            ).copy()

        else:
            # Split evenly between deficits and surpluses
            outflow_count = (chart_limit + 1) // 2
            inflow_count = chart_limit // 2

            top_outflow = rebal_df.nsmallest(
                outflow_count, "avg_net_flow"
            )

            top_inflow = rebal_df.nlargest(
                inflow_count, "avg_net_flow"
            )

            bar_df = pd.concat(
                [top_outflow, top_inflow]
            ).drop_duplicates("station")

        bar_df["status"] = bar_df["avg_net_flow"].apply(
            lambda x: "Surplus (Overflowing)" if x > 0 else "Deficit (Emptying)"
        )

        # Sort stations for easier comparison
        bar_df = bar_df.sort_values("avg_net_flow", ascending=True)

        bar_chart = (
            alt.Chart(bar_df)
            .mark_bar(cornerRadiusEnd=4)
            .encode(
                x=alt.X(
                    "avg_net_flow:Q",
                    title="Avg Net Flow (Arrivals − Departures)",
                    axis=alt.Axis(format="d"),
                ),
                y=alt.Y(
                    "station:N",
                    sort=alt.SortField(
                        field="avg_net_flow",
                        order="ascending"
                    ),
                    title=None,
                    axis=alt.Axis(
                        labelLimit=350,
                        labelFontSize=12,
                        labelPadding=8,
                    ),
                ),
                color=alt.Color(
                    "status:N",
                    scale=alt.Scale(
                        domain=["Surplus (Overflowing)", "Deficit (Emptying)"],
                        range=["#0EA5E9", "#EF4444"],
                    ),
                    legend=alt.Legend(orient="top", title=None),
                ),
                tooltip=[
                    alt.Tooltip("station:N", title="Station"),
                    alt.Tooltip(
                        "avg_net_flow:Q",
                        title="Avg Net Flow / Window",
                        format="+.0f",
                    ),
                    alt.Tooltip("dock_count:Q", title="Dock Count", format="d"),
                    alt.Tooltip(
                        "net_outflow_pct_of_capacity:Q",
                        title="Outflow % Capacity",
                        format="+.0f",
                    ),
                    alt.Tooltip(
                        "pct_days_imbalanced:Q",
                        title="% Weekdays w/ Net Outflow",
                        format=".0f",
                    ),
                ],
            )
            .properties(
                height=chart_limit * 55,
                padding={"left": 5, "right": 15, "top": 5, "bottom": 5},
            )
        )

        st.altair_chart(bar_chart, use_container_width=True)

        # Dynamic key finding
        top_deficit = rebal_df.nsmallest(1, "avg_net_flow").iloc[0]
        top_surplus = rebal_df.nlargest(1, "avg_net_flow").iloc[0]

        show_key_finding(
            f"**Key finding:** During {rush_window.lower()}, "
            f"**{top_deficit['station']}** suffers the steepest dock deficit "
            f"(**{top_deficit['avg_net_flow']:+.0f} bikes/window**), while "
            f"**{top_surplus['station']}** absorbs the largest surplus "
            f"(**{top_surplus['avg_net_flow']:+.0f} bikes/window**)."
        )

        st.divider()

        # ======================================================================
        # MIDDLE ROW: HOURLY FLOW PROFILE + FREQUENCY OF IMBALANCE
        # ======================================================================

        col_hourly, col_frequency = st.columns([1, 1.3], gap="medium")

        # ======================================================================
        # LEFT: 24-HOUR WEEKDAY NET FLOW PROFILE
        # ======================================================================
        with col_hourly:

            st.subheader("24-Hour Weekday Net Flow Profile")
            st.caption(
                "Track how selected bottleneck stations change from net outflow "
                "to net inflow throughout the day."
            )

            # Default stations based on Bottleneck View
            if flow_focus == "Emptying Only (Deficit)":

                default_stations = rebal_df.nsmallest(
                    5, "avg_net_flow"
                )["station"].tolist()

                line_palette = [
                    "#EF4444", "#F97316", "#D97706",
                    "#7C3AED", "#059669"
                ]

            elif flow_focus == "Overflowing Only (Surplus)":

                default_stations = rebal_df.nlargest(
                    5, "avg_net_flow"
                )["station"].tolist()

                line_palette = [
                    "#0EA5E9", "#0284C7", "#059669",
                    "#7C3AED", "#D97706"
                ]

            else:

                top_outflow = rebal_df.nsmallest(
                    3, "avg_net_flow"
                )["station"].tolist()

                top_inflow = rebal_df.nlargest(
                    2, "avg_net_flow"
                )["station"].tolist()

                default_stations = list(
                    dict.fromkeys(top_outflow + top_inflow)
                )[:5]

                line_palette = [
                    "#EF4444", "#F97316", "#D97706",
                    "#0EA5E9", "#0284C7"
                ]

            selected_stations = st.multiselect(
                "Compare Stations",
                options=rebal_df["station"].dropna().unique().tolist(),
                default=default_stations,
                key=f"{key_prefix}_hourly_stations_multiselect_v2",
            )

            if selected_stations:

                hourly_profile_df = load_24h_weekday_profile(
                    selected_stations
                ).copy()

                for col in [
                    "avg_departures",
                    "avg_arrivals",
                    "avg_net_flow",
                ]:
                    if col in hourly_profile_df.columns:
                        hourly_profile_df[col] = (
                            hourly_profile_df[col].round(0).astype(int)
                        )

                # Hourly net flow line chart
                line_chart = (
                    alt.Chart(hourly_profile_df)
                    .mark_line(
                        point=True,
                        strokeWidth=2.5,
                    )
                    .encode(
                        x=alt.X(
                            "london_hour:O",
                            title="Hour of Day",
                            axis=alt.Axis(
                                labelAngle=0,
                                labelFontSize=11,
                                titleFontSize=12,
                            ),
                        ),
                        y=alt.Y(
                            "avg_net_flow:Q",
                            title="Average Net Flow (Bikes)",
                            axis=alt.Axis(
                                labelFontSize=11,
                                titleFontSize=12,
                            ),
                        ),
                        color=alt.Color(
                            "station:N",
                            scale=alt.Scale(
                                range=line_palette,
                            ),
                            legend=alt.Legend(
                                title="Station",
                                orient="bottom",
                                columns=3,
                                labelFontSize=11,
                                titleFontSize=12,
                            ),
                        ),
                        tooltip=[
                            alt.Tooltip("station:N", title="Station"),
                            alt.Tooltip("london_hour:O", title="Hour"),
                            alt.Tooltip(
                                "avg_net_flow:Q",
                                title="Average Net Flow",
                                format=",.0f",
                            ),
                        ],
                    )
                    .properties(
                        height=320,
                    )
                )

                # Zero reference line
                zero_line = (
                    alt.Chart(pd.DataFrame({"zero": [0]}))
                    .mark_rule(
                        color="black",
                        strokeDash=[5, 5],
                        strokeWidth=1,
                    )
                    .encode(
                        y="zero:Q",
                    )
                )

                # Display combined chart
                st.altair_chart(
                    (zero_line + line_chart).interactive(),
                    use_container_width=True,
                )

                # Key finding: Hourly directional shift
                if rush_window == "Morning Rush (08:00–10:00)":
                    show_key_finding(
                        "**Key finding:** Major rail hubs such as **Waterloo** "
                        "experience sharp bike **deficits** as commuters travel "
                        "from stations to workplaces."
                    )
                else:
                    show_key_finding(
                        "**Key finding:** During the evening rush, major rail hubs "
                        "experience bike **surpluses** as commuters return home, "
                        "requiring dock space to be cleared."
                    )

            else:
                st.info(
                    "Select at least one station to view its hourly profile."
                )

        # ======================================================================
        # RIGHT: FREQUENCY OF DIRECTIONAL IMBALANCE
        # Aligned with Top 5 Bottleneck Stations
        # ======================================================================
        with col_frequency:

            # Select frequency metric based on rush period
            if rush_window == "Morning Rush (08:00–10:00)":
                frequency_col = "pct_days_imbalanced"
                frequency_subtitle = (
                    "How frequently the top bottleneck stations experience "
                    "bike deficits during morning rush."
                )
            else:
                frequency_col = "pct_evenings_with_net_inflow"
                frequency_subtitle = (
                    "How frequently the top bottleneck stations experience "
                    "bike surpluses during evening rush."
                )

            st.subheader("Frequency of Imbalance")
            st.caption(frequency_subtitle)

            # Use the SAME stations selected in the bottleneck chart
            station_sort = bar_df["station"].drop_duplicates().tolist()

            frequency_df = (
                bar_df[["station"]]
                .drop_duplicates()
                .merge(
                    rebal_df[["station", frequency_col]],
                    on="station",
                    how="left",
                )
                .dropna(subset=[frequency_col])
                .copy()
            )

            # Preserve bottleneck chart ordering
            frequency_df["station"] = pd.Categorical(
                frequency_df["station"],
                categories=station_sort,
                ordered=True,
            )
            frequency_df = frequency_df.sort_values("station")

            if not frequency_df.empty:
                frequency_color = (
                    "#EF4444"
                    if rush_window == "Morning Rush (08:00–10:00)"
                    else "#0EA5E9"
                )

                min_value = frequency_df[frequency_col].min()
                max_value = frequency_df[frequency_col].max()

                # Dynamic scale to highlight differences
                axis_padding = max(0.5, (max_value - min_value) * 0.2)
                axis_min = max(0.0, min_value - axis_padding)
                axis_max = min(105.0, max_value + axis_padding)

                if axis_max <= axis_min:
                    axis_max = min(105.0, axis_min + 1.0)

                shared_y_scale = alt.Scale(paddingInner=0.4, paddingOuter=0.2)

                # LEFT: Station names
                station_labels = (
                    alt.Chart(frequency_df)
                    .mark_text(
                        align="right",
                        baseline="middle",
                        fontSize=13,
                        color="#64748B",
                    )
                    .encode(
                        y=alt.Y(
                            "station:N",
                            sort=station_sort,
                            axis=None,
                            scale=shared_y_scale,
                        ),
                        x=alt.value(175),
                        text="station:N",
                        tooltip=[
                            alt.Tooltip("station:N", title="Station"),
                        ],
                    )
                    .properties(
                        width=175,
                        height=270,
                    )
                )

                # RIGHT: Frequency dot plot
                frequency_dots = (
                    alt.Chart(frequency_df)
                    .mark_point(
                        filled=True,
                        size=130,
                        color=frequency_color,
                    )
                    .encode(
                        x=alt.X(
                            f"{frequency_col}:Q",
                            title="% of Weekdays",
                            scale=alt.Scale(
                                domain=[axis_min, axis_max],
                                zero=False,
                                nice=False,
                            ),
                            axis=alt.Axis(
                                format=".1f",
                                tickCount=5,
                                labelFontSize=12,
                                titleFontSize=13,
                                grid=True,
                                labelPadding=8,
                            ),
                        ),
                        y=alt.Y(
                            "station:N",
                            sort=station_sort,
                            axis=None,
                            scale=shared_y_scale,
                        ),
                        tooltip=[
                            alt.Tooltip("station:N", title="Station"),
                            alt.Tooltip(
                                f"{frequency_col}:Q",
                                title="% of Weekdays",
                                format=".1f",
                            ),
                        ],
                    )
                )

                # Percentage labels (baseline="middle" keeps text centered on each dot)
                frequency_values = (
                    alt.Chart(frequency_df)
                    .mark_text(
                        align="left",
                        baseline="middle",
                        dx=9,
                        fontSize=13,
                        fontWeight="bold",
                        color=frequency_color,
                    )
                    .encode(
                        x=alt.X(
                            f"{frequency_col}:Q",
                            scale=alt.Scale(
                                domain=[axis_min, axis_max],
                                zero=False,
                                nice=False,
                            ),
                        ),
                        y=alt.Y(
                            "station:N",
                            sort=station_sort,
                            axis=None,
                            scale=shared_y_scale,
                        ),
                        text=alt.Text(
                            f"{frequency_col}:Q",
                            format=".1f",
                        ),
                    )
                )

                # Combine station labels and dot plot
                frequency_final_chart = (
                    alt.hconcat(
                        station_labels,
                        (frequency_dots + frequency_values).properties(
                            width=490,
                            height=270,
                        ),
                        spacing=5,
                    )
                    .resolve_scale(y="shared")
                    .configure_view(strokeWidth=0)
                )

                st.altair_chart(
                    frequency_final_chart,
                    use_container_width=True,
                )

                # Key finding: Frequency of imbalance
                top_freq = frequency_df.iloc[0]

                if rush_window == "Morning Rush (08:00–10:00)":
                    show_key_finding(
                        f"**Key finding:** **{top_freq['station']}** leads "
                        f"selected bottleneck stations in morning deficit "
                        f"frequency (**{top_freq[frequency_col]:.1f}%** of weekdays)."
                    )
                else:
                    show_key_finding(
                        f"**Key finding:** **{top_freq['station']}** leads "
                        f"selected bottleneck stations in evening surplus "
                        f"frequency (**{top_freq[frequency_col]:.1f}%** of weekdays)."
                    )

            else:
                st.info(
                    "Frequency data is unavailable for the selected "
                    "bottleneck stations."
                )

        st.divider()
        # ======================================================================
        # BOTTOM ROW (Full Width): Priority Rebalancing Dispatch Table + CSV
        # ======================================================================

        key_prefix = locals().get("key_prefix", "rebalancing")

        rush_window = st.radio(
            "Rush Window",
            options=[
                "Morning Rush (08:00–10:00)",
                "Evening Rush (17:00–19:00)",
            ],
            horizontal=True,
            key=f"{key_prefix}_dispatch_rush_window",
        )

        st.subheader(f"Top 10 Priority Rebalancing Stations — {rush_window}")

        st.caption(
            "Operational dispatch list ranked by the severity of station "
            "imbalance. Negative net flow indicates bike shortages; "
            "positive net flow indicates bike surpluses."
        )

        # Select the correct frequency metric
        if rush_window == "Morning Rush (08:00–10:00)":
            frequency_col = "pct_days_imbalanced"
            frequency_label = "% Weekdays with Deficit"
        else:
            frequency_col = "pct_evenings_with_net_inflow"
            frequency_label = "% Weekdays with Surplus"

        # Rank stations according to selected bottleneck view
        if flow_focus == "Emptying Only (Deficit)":
            priority_df = (
                rebal_df[rebal_df["avg_net_flow"] < 0]
                .nsmallest(10, "avg_net_flow")
                .copy()
            )
        elif flow_focus == "Overflowing Only (Surplus)":
            priority_df = (
                rebal_df[rebal_df["avg_net_flow"] > 0]
                .nlargest(10, "avg_net_flow")
                .copy()
            )
        else:
            priority_df = (
                rebal_df.assign(severity=rebal_df["avg_net_flow"].abs())
                .nlargest(10, "severity")
                .copy()
            )

        if not priority_df.empty:
            # Assign priority ranking
            priority_df.insert(0, "Priority", range(1, len(priority_df) + 1))

            # Operational dispatch action
            priority_df["Dispatch Action"] = priority_df["avg_net_flow"].apply(
                lambda x: "🔴 Drop Off Bikes" if x < 0 else "🔵 Clear Bikes"
            )

            # Prepare display columns
            display_columns = [
                "Priority",
                "station",
                "Dispatch Action",
                "avg_net_flow",
            ]
            rename_columns = {
                "station": "Station Name",
                "avg_net_flow": "Avg Net Flow (Bikes)",
            }

            if "dock_count" in priority_df.columns:
                display_columns.append("dock_count")
                rename_columns["dock_count"] = "Dock Count"

            # Add capacity metric where available and relevant
            if (
                rush_window == "Morning Rush (08:00–10:00)"
                and "net_outflow_pct_of_capacity" in priority_df.columns
            ):
                display_columns.append("net_outflow_pct_of_capacity")
                rename_columns["net_outflow_pct_of_capacity"] = "Outflow % of Capacity"
            elif (
                rush_window == "Evening Rush (17:00–19:00)"
                and "net_inflow_pct_of_capacity" in priority_df.columns
            ):
                display_columns.append("net_inflow_pct_of_capacity")
                rename_columns["net_inflow_pct_of_capacity"] = "Inflow % of Capacity"

            # Add frequency metric
            if frequency_col in priority_df.columns:
                display_columns.append(frequency_col)
                rename_columns[frequency_col] = frequency_label

            # Build dispatch table
            dispatch_table = (
                priority_df[display_columns]
                .rename(columns=rename_columns)
                .copy()
            )

            # Display table
            st.dataframe(
                dispatch_table,
                use_container_width=True,
                hide_index=True,
                height=420,
                column_config={
                    "Priority": st.column_config.NumberColumn(
                        "Priority",
                        format="%d",
                        help="Dispatch priority ranking.",
                    ),
                    "Station Name": st.column_config.TextColumn(
                        "Station",
                        width="medium",
                    ),
                    "Dispatch Action": st.column_config.TextColumn(
                        "Dispatch Action",
                        width="medium",
                        help=(
                            "Drop off bikes at deficit stations; "
                            "clear bikes from surplus stations."
                        ),
                    ),
                    "Avg Net Flow (Bikes)": st.column_config.NumberColumn(
                        "Avg Net Flow (Bikes)",
                        format="%+.1f",
                        help="Negative = bike deficit; positive = bike surplus.",
                    ),
                    "Dock Count": st.column_config.NumberColumn(
                        "Dock Count",
                        format="%d",
                    ),
                    "Outflow % of Capacity": st.column_config.NumberColumn(
                        "Outflow % of Capacity",
                        format="%.1f%%",
                    ),
                    "Inflow % of Capacity": st.column_config.NumberColumn(
                        "Inflow % of Capacity",
                        format="%.1f%%",
                    ),
                    frequency_label: st.column_config.NumberColumn(
                        frequency_label,
                        format="%.1f%%",
                    ),
                },
            )

            # CSV export
            st.download_button(
                label="⬇ Download Dispatch Priority CSV",
                data=dispatch_table.to_csv(index=False).encode("utf-8"),
                file_name=f"rebalancing_top10_{key_prefix}.csv",
                mime="text/csv",
                key=f"{key_prefix}_download_csv",
            )
        else:
            st.info("No stations match the selected rebalancing filter.")

    # ======================================================================
    # RENDER MORNING AND EVENING RUSH TABS
    # ======================================================================

    with tab_am:
        st.write("Morning Rush tab loaded.")

        _render_rush_tab(
            "Morning Rush (08:00–10:00)",
            key_prefix="am_08_10"
        )

    with tab_pm:
        st.write("Evening Rush tab loaded.")

        _render_rush_tab(
            "Evening Rush (17:00–19:00)",
            key_prefix="pm_17_19"
        )
# ==============================================================================
# 7. DATA QUALITY: MISSING BIKE IDS & UNRETURNED HIRES
# ==============================================================================

@st.cache_data(ttl=3600)
def load_summary_annual():
    sql = f"""
    SELECT
        EXTRACT(YEAR FROM start_date) AS year,
        COUNT(*) AS total_hires,
        COUNTIF(bike_id IS NULL) AS missing_bike_id_hires,
        COUNTIF(end_station_name = 'Unreturned') AS unreturned_hires,
        COUNTIF(
            bike_id IS NULL AND end_station_name = 'Unreturned'
        ) AS missing_id_unreturned_hires
    FROM `{PROJECT}.{DATASET}.fact_hires`
    WHERE start_date >= TIMESTAMP '2017-01-01'
      AND start_date < TIMESTAMP '2023-01-01'
    GROUP BY year
    ORDER BY year
    """
    return get_client().query(sql).to_dataframe()


def load_missing_bike_annual():
    annual = load_summary_annual()[
        ["year", "total_hires", "missing_bike_id_hires"]
    ].copy()
    annual["pct_missing_bike_id"] = (
        100 * annual["missing_bike_id_hires"] / annual["total_hires"]
    ).round(6)
    return annual


@st.cache_data(ttl=3600)
def load_missing_bike_end_stations():
    sql = f"""
    SELECT
        end_station_name,
        COUNT(*) AS missing_bike_id_hires,
        ROUND(100 * SAFE_DIVIDE(
            COUNT(*), SUM(COUNT(*)) OVER ()
        ), 4) AS pct_of_missing_bike_id_hires
    FROM `{PROJECT}.{DATASET}.fact_hires`
    WHERE DATE(start_date) >= DATE '2017-01-01'
      AND DATE(start_date) < DATE '2023-01-01'
      AND bike_id IS NULL
    GROUP BY end_station_name
    ORDER BY missing_bike_id_hires DESC, end_station_name
    """
    return get_client().query(sql).to_dataframe()


def load_unreturned_annual():
    df = load_summary_annual()[
        ["year", "total_hires", "unreturned_hires"]
    ].copy()
    if not df.empty:
        df["pct_unreturned"] = (
            100 * df["unreturned_hires"] / df["total_hires"]
        ).round(4)
        previous = df["unreturned_hires"].shift(1)
        df["yoy_change_hires"] = df["unreturned_hires"] - previous
        df["yoy_change_pct"] = (
            df["yoy_change_hires"].div(previous.where(previous.ne(0))) * 100
        ).round(2)
    return df


@st.cache_data(ttl=3600)
def load_unreturned_monthly():
    sql = f"""
    WITH monthly AS (
        SELECT
            DATE_TRUNC(DATE(start_date), MONTH) AS month_start,
            COUNT(*) AS total_hires,
            COUNTIF(end_station_name = 'Unreturned') AS unreturned_hires
        FROM `{PROJECT}.{DATASET}.fact_hires`
        WHERE DATE(start_date) >= DATE '2017-01-01'
          AND DATE(start_date) < DATE '2018-01-01'
        GROUP BY month_start
    ),
    calendar_months AS (
        SELECT month_start
        FROM UNNEST(GENERATE_DATE_ARRAY(
            DATE '2017-01-01',
            DATE '2017-12-01',
            INTERVAL 1 MONTH
        )) AS month_start
    )
    SELECT
        calendar_months.month_start,
        FORMAT_DATE('%b', calendar_months.month_start) AS month,
        COALESCE(monthly.total_hires, 0) AS total_hires,
        COALESCE(monthly.unreturned_hires, 0) AS unreturned_hires,
        ROUND(100 * SAFE_DIVIDE(
            monthly.unreturned_hires, monthly.total_hires
        ), 4) AS pct_unreturned
    FROM calendar_months
    LEFT JOIN monthly USING (month_start)
    ORDER BY calendar_months.month_start
    """
    df = get_client().query(sql).to_dataframe()
    if not df.empty:
        previous = df["unreturned_hires"].shift(1)
        df["mom_change_hires"] = df["unreturned_hires"] - previous
        df["mom_change_pct"] = (
            df["mom_change_hires"].div(previous.where(previous.ne(0))) * 100
        ).round(2)
    return df


@st.cache_data(ttl=3600)
def load_unreturned_bike_summary():
    sql = f"""
    WITH ranked AS (
        SELECT
            bike_id,
            COUNT(*) AS unreturned_hires
        FROM `{PROJECT}.{DATASET}.fact_hires`
        WHERE DATE(start_date) >= DATE '2017-06-01'
          AND DATE(start_date) < DATE '2017-08-01'
          AND end_station_name = 'Unreturned'
        GROUP BY bike_id
    )
    SELECT
        bike_id,
        unreturned_hires,
        CASE
            WHEN bike_id IS NULL THEN NULL
            ELSE CAST(FLOOR(bike_id / 1000) * 1000 AS INT64)
        END AS bike_id_thousand
    FROM ranked
    ORDER BY unreturned_hires DESC, bike_id
    """
    return get_client().query(sql).to_dataframe()


@st.cache_data(ttl=3600)
def load_top_unreturned_stations():
    sql = f"""
    WITH top_bikes AS (
        SELECT
            bike_id,
            COUNT(*) AS total_unreturned_hires,
            ROW_NUMBER() OVER (
                ORDER BY COUNT(*) DESC, bike_id
            ) AS bike_rank
        FROM `{PROJECT}.{DATASET}.fact_hires`
        WHERE DATE(start_date) >= DATE '2017-06-01'
          AND DATE(start_date) < DATE '2017-08-01'
          AND end_station_name = 'Unreturned'
          AND bike_id IS NOT NULL
        GROUP BY bike_id
        ORDER BY total_unreturned_hires DESC, bike_id
        LIMIT 10
    )
    SELECT
        top_bikes.bike_rank,
        hires.bike_id,
        top_bikes.total_unreturned_hires,
        hires.start_station_name,
        COUNT(*) AS unreturned_hires_from_station,
        ROUND(100 * SAFE_DIVIDE(
            COUNT(*), top_bikes.total_unreturned_hires
        ), 2) AS pct_of_bike_unreturned_hires
    FROM `{PROJECT}.{DATASET}.fact_hires` hires
    JOIN top_bikes USING (bike_id)
    WHERE DATE(hires.start_date) >= DATE '2017-06-01'
      AND DATE(hires.start_date) < DATE '2017-08-01'
      AND hires.end_station_name = 'Unreturned'
    GROUP BY
        top_bikes.bike_rank,
        hires.bike_id,
        top_bikes.total_unreturned_hires,
        hires.start_station_name
    ORDER BY
        top_bikes.bike_rank,
        unreturned_hires_from_station DESC,
        hires.start_station_name
    """
    return get_client().query(sql).to_dataframe()


# ==============================================================================
# 7. PAGE RENDERERS (SUMMARY, NETWORK, REBALANCING, LOW-DEMAND)
# ==============================================================================


def render_summary():
    st.header("Executive Summary")
    st.caption("Network baseline, peak bottlenecks & operational value")
    annual_summary = load_summary_annual()
    if annual_summary.empty:
        st.info("No hire data is available for 2017–2022.")
        return

    # --- 1. 2017–2022 Baseline KPIs ---
    total_hires = int(annual_summary["total_hires"].sum())
    unreturned_hires = int(annual_summary["unreturned_hires"].sum())
    unreturned_pct = (unreturned_hires / total_hires * 100) if total_hires else 0
    busiest_year = annual_summary.loc[annual_summary["total_hires"].idxmax()]

    kpi1, kpi2, kpi3 = st.columns(3)
    kpi1.metric("Total Hires (2017-2022)", f"{total_hires:,}")
    kpi2.metric(
        "Peak Year Volume",
        f"{int(busiest_year['total_hires']):,}",
        delta=f"Year {int(busiest_year['year'])}",
        delta_color="off",
    )
    kpi3.metric(
        "Unreturned Share",
        f"{unreturned_pct:.3f}%",
        delta=f"{unreturned_hires:,} unreturned",
        delta_color="off",
    )

    # --- 2. Annual Growth Bar Chart ---
    hires_chart = (
        alt.Chart(annual_summary)
        .mark_bar(color="#2563EB")
        .encode(
            x=alt.X("year:O", title="Start year"),
            y=alt.Y("total_hires:Q", title="Hires"),
            tooltip=[
                alt.Tooltip("year:O", title="Year"),
                alt.Tooltip("total_hires:Q", title="Hires", format=","),
            ],
        )
        .properties(height=280)
    )
    st.altair_chart(hires_chart, width="stretch")

    # --- 3. Operational Snapshot Cards ---
    morning_ranking = load_morning_rebalancing()
    evening_ranking = load_evening_rebalancing()
    low_rides = load_bottom_40_stations()

    snap1, snap2, snap3 = st.columns(3)

    with snap1:
        with st.container(border=True):
            st.caption("Top Morning Outflow (08:00–10:00)")
            if not morning_ranking.empty:
                top_am = morning_ranking.nlargest(1, "avg_net_outflow").iloc[0]
                st.metric(
                    str(top_am["station"]),
                    f"{top_am['avg_net_outflow']:.1f} net dep/AM",
                    delta=f"{top_am['pct_days_imbalanced']:.1f}% of mornings",
                    delta_color="off",
                )

    with snap2:
        with st.container(border=True):
            st.caption("Top Evening Inflow (17:00–19:00)")

            if not evening_ranking.empty:
                top_pm = evening_ranking.nlargest(
                    1, "avg_net_flow"
                ).iloc[0]

                pct_evenings = top_pm["pct_evenings_with_net_inflow"]

                st.metric(
                    str(top_pm["station"]),
                    f"{top_pm['avg_net_flow']:.1f} net arr/PM",
                    delta=(
                        f"{pct_evenings:.1f}% of evenings"
                        if pd.notna(pct_evenings)
                        else "N/A"
                    ),
                    delta_color="off",
                )


    with snap3:
        with st.container(border=True):
            st.caption("Lowest-Demand Station")
            if not low_rides.empty:
                bottom_st = low_rides.iloc[0]
                st.metric(
                    str(bottom_st["station_name"]),
                    f"{bottom_st['avg_rides_per_active_day']:.1f} rides/active day",
                    delta=f"{bottom_st['share_days_with_rides'] * 100:.0f}% active days",
                    delta_color="off",
                )
            else:
                st.info("No stations with ≥ 365 open days found.")
        
    # --- 4. Business Value Takeaways ---
    st.divider()
    st.subheader("Business Value")
    st.markdown(
        """
- **:alarm_clock: Saves time:**
  Station-level demand, corridor maps, and hourly flow summaries in **Network & Demand**
  help operations teams prioritize **where and when** to review capacity or schedule
  rebalancing, instead of relying on manual trip-by-trip analysis.

- **:money_with_wings: Controls costs and supports revenue:**
  Identifying underused capacity in **Low Demand Stations** and recurring supply-demand
  imbalances in **Peak-Hour Rebalancing** **guides dock reallocation** and **bike positioning**,
  helping avoid unnecessary capacity expansion while improving availability where demand is strongest.

- **:briefcase: Supports company goals:**
  Pairing this multi-year baseline with the operational deep-dives provides clear evidence for
  **more reliable service**, **better operational decisions**, and a **smoother customer experience**.

- **:bike: Missing data insights:**
  The unreturned-hire baseline here and the **Data Quality: Missing Bikes** view help identify
  **data quality issues** and **operational risks**, supporting better **bike tracking** and
  **customer service**.
        """
    )

def render_overview():
    st.header("Network & Demand")
    st.caption("Annual journey metrics, 3D route corridors & hourly demand rhythms")

    years = load_years()
    year_options = [int(year) for year in years["year"]]

    if not year_options:
        st.info("No hire data is available.")
        st.stop()

    st.markdown(
        """
        <style>
        .st-key-year_selector label {
            font-size: 1.1rem;
            font-weight: 600;
        }
        .st-key-year_selector div[data-baseweb="select"] > div {
            min-height: 3.25rem;
            font-size: 1.25rem;
        }
        .st-key-year_selector div[data-baseweb="select"] input {
            font-size: 1.25rem;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    # --- 1. Page-Scoped Sidebar Filters ---
    with st.sidebar.expander("Network & Demand Filters", expanded=True):
        selected_year = st.selectbox(
            "Year",
            options=year_options,
            index=max(len(year_options) - 2, 0),
            key="year_selector",
        )
        top_n = st.slider(
            "Max routes shown",
            10,
            500,
            150,
            key="overview_top_n",
        )
        active_station_count = st.slider(
            "Most active stations shown",
            1,
            50,
            20,
            key="overview_active_stations",
        )

    # --- 2. Station Activity & Coordinates Prep ---
    stations = load_stations().copy()
    station_flows = load_station_flows(selected_year)
    stations = stations.merge(station_flows, on="station_name", how="left")
    stations[["from_journeys", "to_journeys"]] = stations[
        ["from_journeys", "to_journeys"]
    ].fillna(0)
    stations["tooltip_text"] = stations["station_name"]

    station_activity = stations["from_journeys"] + stations["to_journeys"]
    active_station_indexes = set(
        station_activity[station_activity > 0].nlargest(active_station_count).index
    )

    stations["station_color"] = [
        [50, 200, 200, 220] if index in active_station_indexes
        else [90, 90, 90, 180]
        for index in stations.index
    ]

    max_station_activity = station_activity.max()
    active_station_activity = station_activity[station_activity > 0]

    if max_station_activity > 0:
        most_active_station_row = stations.loc[station_activity.idxmax()]
        most_active_station = most_active_station_row["station_name"]
        most_active_station_departures = most_active_station_row["from_journeys"]
        most_active_station_arrivals = most_active_station_row["to_journeys"]

        least_active_station_row = stations.loc[active_station_activity.idxmin()]
        least_active_station = least_active_station_row["station_name"]
        least_active_station_departures = least_active_station_row["from_journeys"]
        least_active_station_arrivals = least_active_station_row["to_journeys"]
        least_active_station_activity = active_station_activity.min()
    else:
        most_active_station = "n/a"
        max_station_activity = 0
        most_active_station_departures = 0
        most_active_station_arrivals = 0
        least_active_station = "n/a"
        least_active_station_departures = 0
        least_active_station_arrivals = 0
        least_active_station_activity = 0

    activity_range = station_activity.max() - station_activity.min()
    if activity_range:
        stations["station_radius"] = (
            10 + (station_activity - station_activity.min()) / activity_range * 70
        )
    else:
        stations["station_radius"] = 10

    # --- 3. Routes & Arcs Prep ---
    routes = load_routes(selected_year, top_n)
    year_kpis = load_year_kpis(selected_year).iloc[0]

    same_station_routes = routes.loc[
        routes["start_station_name"] == routes["end_station_name"]
    ].copy()
    arc_routes = routes.loc[
        routes["start_station_name"] != routes["end_station_name"]
    ].copy()

    station_coordinates = stations.set_index("station_name")[["latitude", "longitude"]]

    arcs = (
        arc_routes
        .join(station_coordinates.add_prefix("start_"), on="start_station_name")
        .join(station_coordinates.add_prefix("end_"), on="end_station_name")
        .dropna(subset=["start_latitude", "end_latitude"])
    )

    same_station_journeys = (
        same_station_routes
        .join(station_coordinates.add_prefix("station_"), on="start_station_name")
        .dropna(subset=["station_latitude", "station_longitude"])
        .join(stations.set_index("station_name")[["station_radius"]], on="start_station_name")
    )

    same_station_journeys["loop_radius"] = same_station_journeys["station_radius"] + 8
    max_loop_journeys = same_station_journeys["journeys"].max()

    if not same_station_journeys.empty and max_loop_journeys > 0:
        same_station_journeys["loop_width"] = (
            same_station_journeys["journeys"] / max_loop_journeys * 8
        )
    else:
        same_station_journeys["loop_width"] = 0

    same_station_journeys["tooltip_text"] = (
        same_station_journeys["start_station_name"]
        + " ("
        + same_station_journeys["journeys"].map(lambda count: f"{int(count):,}")
        + " journeys)"
    )

    arcs["tooltip_text"] = (
        arcs["start_station_name"]
        + " → "
        + arcs["end_station_name"]
        + " ("
        + arcs["journeys"].map(lambda count: f"{int(count):,}")
        + " journeys)"
    )

    arcs["arc_height"] = arcs["start_station_name"].lt(
        arcs["end_station_name"]
    ).map({True: 0.2, False: 0.4})

    if not arcs.empty and arcs["journeys"].max() > 0:
        arcs["arc_width"] = arcs["journeys"] / arcs["journeys"].max() * 10
        journey_range = arcs["journeys"].max() - arcs["journeys"].min()
        if journey_range > 0:
            color_scale = (arcs["journeys"] - arcs["journeys"].min()) / journey_range
        else:
            color_scale = arcs["journeys"] * 0
    else:
        arcs["arc_width"] = 0
        color_scale = arcs["journeys"]

    gray = (100, 100, 150)
    blue = (10, 50, 221)
    arcs["arc_color"] = color_scale.map(
        lambda value: [
            round(gray_channel + value * (blue_channel - gray_channel))
            for gray_channel, blue_channel in zip(gray, blue)
        ] + [180]
    )

    # --- 4. Duration KPI Formatting ---
    def _format_minutes(seconds_val):
        if seconds_val is not None and math.isfinite(float(seconds_val)):
            return f"{float(seconds_val) / 60:.1f} min"
        return "n/a"

    average_duration_label = _format_minutes(year_kpis["average_duration_s"])
    median_duration_label = _format_minutes(year_kpis["median_duration_s"])
    minimum_duration_label = _format_minutes(year_kpis["minimum_duration_s"])
    maximum_duration_label = _format_minutes(year_kpis["maximum_duration_s"])

    # --- 5. Organized KPI Grid ---
    st.markdown(
        """
        <style>
        .st-key-overview-kpis [data-testid="stMetric"] {
            align-items: center;
            text-align: center;
        }
        .st-key-overview-kpis [data-testid="stMetricLabel"],
        .st-key-overview-kpis [data-testid="stMetricValue"],
        .st-key-overview-kpis [data-testid="stMetricDelta"] {
            display: flex;
            justify-content: center;
            text-align: center;
            width: 100%;
        }
        .st-key-overview-kpis [data-testid="stMetricLabel"] *,
        .st-key-overview-kpis [data-testid="stMetricValue"] * {
            text-align: center;
            width: 100%;
        }
        .st-key-station-extremes [data-testid="stMetricValue"],
        .st-key-station-extremes [data-testid="stMetricValue"] * {
            font-size: 1.15rem !important;
            line-height: 1.3;
            white-space: normal;
            word-break: break-word;
        }
        .st-key-station-extremes [data-testid="stCaptionContainer"] {
            text-align: center;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    with st.container(key="overview-kpis"):
        # Row 1: Volume & Duration Summary (4 equal columns)
        r1 = st.columns(4)
        with r1[0].container(border=True):
            st.metric(
                f"Total Hires ({selected_year})",
                f"{int(year_kpis['total_journeys']):,}",
            )
        with r1[1].container(border=True):
            st.metric("Average Duration", average_duration_label)
        with r1[2].container(border=True):
            st.metric("Median Duration", median_duration_label)
        with r1[3].container(border=True):
            st.metric(
                "Min / Max Duration",
                f"{minimum_duration_label.replace(' min', '')} – {maximum_duration_label}",
            )

        # Row 2: Station Extremes (2 wide columns)
        with st.container(key="station-extremes"):
            r2 = st.columns(2)
            with r2[0].container(border=True):
                st.metric("Most Active Station", str(most_active_station))
                if max_station_activity > 0:
                    st.caption(
                        f"{int(most_active_station_departures):,} departures + "
                        f"{int(most_active_station_arrivals):,} arrivals"
                    )
            with r2[1].container(border=True):
                st.metric("Least Active Station (with trips)", str(least_active_station))
                if max_station_activity > 0:
                    st.caption(
                        f"{int(least_active_station_activity):,} total trips "
                        f"({int(least_active_station_departures):,} out / {int(least_active_station_arrivals):,} in)"
                    )

    st.divider()

    # --- 6. Spatial ("Where") & Temporal ("When") Views ---
    tab_spatial, tab_temporal, tab_monthly_utilization = st.tabs(
        [
            "Top Routes and Stations",
            "Hourly Utilization",
            "Monthly Utilization",
        ]
    )

    with tab_spatial:
        arc_layer = pdk.Layer(
            "ArcLayer",
            arcs,
            get_source_position=["start_longitude", "start_latitude"],
            get_target_position=["end_longitude", "end_latitude"],
            get_width="arc_width",
            get_height="arc_height",
            get_source_color=[255, 255, 255, 20],
            get_target_color="arc_color",
            pickable=True,
        )

        station_layer = pdk.Layer(
            "ScatterplotLayer",
            stations,
            get_position=["longitude", "latitude"],
            get_radius="station_radius",
            get_fill_color="station_color",
            pickable=True,
        )

        same_station_layer = pdk.Layer(
            "ScatterplotLayer",
            same_station_journeys,
            get_position=["station_longitude", "station_latitude"],
            get_radius="loop_radius",
            get_line_color=[10, 50, 221, 220],
            get_line_width="loop_width",
            line_width_units="pixels",
            line_width_max_pixels=6,
            filled=False,
            stroked=True,
            pickable=True,
        )


        def rgb_to_hex(color_series, fallback="#64748B"):
            if color_series is None or len(color_series) == 0:
                return fallback
            # Pick a bright/representative entry (e.g., max brightness/alpha or last row)
            sample = color_series.iloc[-1]
            if isinstance(sample, (list, tuple)) and len(sample) >= 3:
                return f"#{int(sample[0]):02x}{int(sample[1]):02x}{int(sample[2]):02x}"
            return fallback

        arc_hex = rgb_to_hex(arcs["arc_color"] if "arc_color" in arcs else None, "#EF4444")
        station_hex = rgb_to_hex(stations["station_color"] if "station_color" in stations else None, "#F97316")
        loop_hex = "#0A32DD"  # Exact match for [10, 50, 221, 220] in same_station_layer

        st.markdown(
            f"""
            <div style="display:flex; gap:20px; flex-wrap:wrap; font-size:0.85rem; margin-bottom:8px;">
                <span><b style="color:{arc_hex};">━━</b> Point-to-point trips (fades in from origin → destination)</span>
                <span><b style="color:{loop_hex};">◯</b> Same-station trips </span>
                <span><b style="color:{station_hex};">●</b> Station hub activity (top stations: cyan) </span>
            </div>
            """,
            unsafe_allow_html=True,
        )
        

        st.pydeck_chart(
            pdk.Deck(
                layers=[station_layer, arc_layer, same_station_layer],
                initial_view_state=pdk.ViewState(
                    latitude=51.51, longitude=-0.12, zoom=11, pitch=35
                ),
                map_style="light",
                tooltip={"text": "{tooltip_text}"},
            ),
            width="stretch",
        )

        if max_station_activity > 0:
            show_key_finding(
                f"**Key finding: {most_active_station}** is the busiest station in "
                f"{selected_year}, with {int(most_active_station_departures):,} "
                f"departures and {int(most_active_station_arrivals):,} arrivals. "
                f"**{least_active_station}** is the least active station in "
                f"{selected_year}, with {int(least_active_station_departures):,} "
                f"departures and {int(least_active_station_arrivals):,} arrivals."
            )

        st.subheader("Top routes")
        visible_route_indexes = arcs.index.union(same_station_journeys.index)

        route_table = (
            routes.loc[
                visible_route_indexes,
                ["start_station_name", "end_station_name", "journeys", "avg_duration_s"],
            ]
            .sort_values("journeys", ascending=False)
            .copy()
        )

        route_table["avg_duration_min"] = (
            route_table.pop("avg_duration_s") / 60
        ).round(1)
        route_table.insert(0, "Rank", range(1, len(route_table) + 1))

        st.dataframe(
            route_table,
            width="stretch",
            hide_index=True,
            column_config={
                "Rank": st.column_config.NumberColumn("Rank", format="%d"),
                "start_station_name": "Start Station",
                "end_station_name": "End Station",
                "journeys": st.column_config.NumberColumn("Journeys", format="%d"),
                "avg_duration_min": st.column_config.NumberColumn(
                    "Avg Duration (min)", format="%.1f"
                ),
            },
        )

    with tab_temporal:
        st.caption(
            f"Average hourly rides in {selected_year} (solid) vs. the 2017–2022 "
            "benchmark (dashed): weekday commuter peaks (08:00 & 17:00) vs. "
            "weekend midday leisure curve (14:00–15:00)."
        )

        # 1. Pass selected_year into load_hourly_demand
        hourly_df = load_hourly_demand(selected_year).copy()

        if hourly_df.empty:
            st.info(f"No hourly demand data available for {selected_year}.")
        else:
            # 2. Clean dtypes
            hourly_df["london_hour"] = pd.to_numeric(
                hourly_df["london_hour"], errors="coerce"
            ).astype(int)
            hourly_df["avg_hourly_rides"] = pd.to_numeric(
                hourly_df["avg_hourly_rides"], errors="coerce"
            )
            hourly_df["day_type"] = hourly_df["day_type"].astype(str).str.strip()
            hourly_df["period"] = hourly_df["period"].astype(str).str.strip()

            # 3. Calculate peak hours for the selected year
            yr_df = hourly_df.loc[hourly_df["period"] == str(selected_year)]
            weekday_df = yr_df.loc[yr_df["day_type"] == "Weekday"]

            weekday_am = (
                weekday_df.loc[weekday_df["london_hour"] < 12]
                .nlargest(1, "avg_hourly_rides")
                .iloc[0]
            )
            weekday_pm = (
                weekday_df.loc[weekday_df["london_hour"] >= 12]
                .nlargest(1, "avg_hourly_rides")
                .iloc[0]
            )
            weekend_peak = (
                yr_df.loc[yr_df["day_type"] == "Weekend"]
                .nlargest(1, "avg_hourly_rides")
                .iloc[0]
            )

            # 4. Render metric cards for selected_year
            h1, h2, h3 = st.columns(3)
            with h1.container(border=True):
                st.metric(
                    f"Peak Weekday Morning ({selected_year})",
                    f"{int(weekday_am['london_hour']):02d}:00",
                    f"{int(weekday_am['avg_hourly_rides']):,} avg rides/hr",
                )
            with h2.container(border=True):
                st.metric(
                    f"Peak Weekday Evening ({selected_year})",
                    f"{int(weekday_pm['london_hour']):02d}:00",
                    f"{int(weekday_pm['avg_hourly_rides']):,} avg rides/hr",
                )
            with h3.container(border=True):
                st.metric(
                    f"Peak Weekend Hour ({selected_year})",
                    f"{int(weekend_peak['london_hour']):02d}:00",
                    f"{int(weekend_peak['avg_hourly_rides']):,} avg rides/hr",
                )

            
            # 5. Choose chart view
            st.subheader("24-Hour Net Flow: Historical Average vs Selected Year")
            chart_view = st.segmented_control(
                "Chart View",
                options=[
                    "2017–2022 Avg Only",
                    "Selected Year vs. 2017–2022 Avg",
                ],
                default="2017–2022 Avg Only",
                key="net_flow_chart_view",
            )

            # Filter data based on selected view
            if chart_view == "2017–2022 Avg Only":
                chart_df = hourly_df[
                    hourly_df["period"] == "2017–2022 Avg"
                ].copy()
            else:
                chart_df = hourly_df.copy()

            # Common chart definition
            hourly_chart = (
                alt.Chart(chart_df)
                .mark_line(point=True, strokeWidth=2.5)
                .encode(
                    x=alt.X(
                        "london_hour:O",
                        title="Hour of Day (London Time)"
                    ),
                    y=alt.Y(
                        "avg_hourly_rides:Q",
                        title="Average Hourly Rides"
                    ),
                    color=alt.Color(
                        "day_type:N",
                        title="Day Type",
                        scale=alt.Scale(
                            domain=["Weekday", "Weekend"],
                            range=["#2563EB", "#10B981"],
                        ),
                    ),
                    tooltip=[
                        alt.Tooltip("period:N", title="Period"),
                        alt.Tooltip("day_type:N", title="Day Type"),
                        alt.Tooltip("london_hour:O", title="Hour"),
                        alt.Tooltip(
                            "avg_hourly_rides:Q",
                            title="Avg Hourly Rides",
                            format=",",
                        ),
                    ],
                )
                .properties(height=360)
            )

            # Apply solid/dashed styling only when comparing periods
            if chart_view == "Selected Year vs. 2017–2022 Avg":
                hourly_chart = hourly_chart.encode(
                    strokeDash=alt.StrokeDash(
                        "period:N",
                        title="Period",
                        scale=alt.Scale(
                            domain=[str(selected_year), "2017–2022 Avg"],
                            range=[[1, 0], [6, 4]],
                        ),
                    ),
                    opacity=alt.condition(
                        alt.datum.period == str(selected_year),
                        alt.value(1.0),
                        alt.value(0.55),
                    ),
                )

            st.altair_chart(hourly_chart, width="stretch")

            # Key finding changes according to selected chart view
            if chart_view == "2017–2022 Avg Only":
                show_key_finding(
                    "**Key finding:** The 2017–2022 historical average "
                    "highlights the typical daily demand pattern, including "
                    f"weekday commuter peaks at "
                    f"**{int(weekday_am['london_hour']):02d}:00** and "
                    f"**{int(weekday_pm['london_hour']):02d}:00**, "
                    f"alongside weekend leisure demand peaking at "
                    f"**{int(weekend_peak['london_hour']):02d}:00**."
                )
            else:
                show_key_finding(
                    f"**Key finding:** Comparing **{selected_year}** (solid) "
                    "against the **2017–2022 average** (dashed) shows how "
                    "weekday commuter spikes shift relative to weekend "
                    f"midday leisure demand. Weekday peaks occur at "
                    f"**{int(weekday_am['london_hour']):02d}:00** and "
                    f"**{int(weekday_pm['london_hour']):02d}:00**, while "
                    f"weekend demand peaks at "
                    f"**{int(weekend_peak['london_hour']):02d}:00**."
                )


    with tab_monthly_utilization:
        rentals = load_monthly_station_rentals()
        if rentals.empty:
            st.info("No monthly rental data is available.")
        else:
            all_station_data = _label_monthly_stations(rentals)
            station_totals = (
                all_station_data.groupby(
                    ["start_station_id", "start_station_name", "station"],
                    as_index=False,
                )["rental_count"]
                .sum()
                .sort_values(
                    ["rental_count", "station"],
                    ascending=[False, True],
                )
            )

            monthly_totals = (
                rentals.groupby("month", as_index=False)["rental_count"]
                .sum()
                .sort_values("rental_count", ascending=False)
            )
            busiest_month = monthly_totals.iloc[0]

            def average_daily_by_calendar_month(station_names, year=None):
                station_data = all_station_data.loc[
                    all_station_data["station"].isin(station_names)
                ]
                if year is not None:
                    station_data = station_data.loc[
                        station_data["month"].str.startswith(f"{year}-")
                    ]
                group_monthly_totals = (
                    station_data.groupby("month", as_index=False)["rental_count"].sum()
                )
                month_starts = pd.to_datetime(
                    group_monthly_totals["month"] + "-01"
                )
                group_monthly_totals["calendar_month"] = month_starts.dt.month
                group_monthly_totals["month_name"] = month_starts.dt.strftime("%b")
                group_monthly_totals["daily_rentals"] = (
                    group_monthly_totals["rental_count"]
                    / month_starts.dt.days_in_month
                )
                return (
                    group_monthly_totals.groupby(
                        ["calendar_month", "month_name"],
                        as_index=False,
                    )["daily_rentals"]
                    .mean()
                    .sort_values("calendar_month")
                )

            all_station_names = station_totals["station"].tolist()
            average_daily_all_stations = average_daily_by_calendar_month(
                all_station_names
            )
            st.subheader(
                "Average Daily Rentals by Calendar Month for Active Stations"
            )
            st.caption(
                "Daily rental average for all matching active stations, by month-of-year, averaged across 2017–2022."
            )
            all_stations_bar_chart = (
                alt.Chart(average_daily_all_stations)
                .mark_bar(color="#4472C4")
                .encode(
                    x=alt.X(
                        "month_name:N",
                        title="Calendar month",
                        sort=average_daily_all_stations["month_name"].tolist(),
                    ),
                    y=alt.Y(
                        "daily_rentals:Q",
                        title="Average rentals per day",
                    ),
                    tooltip=[
                        alt.Tooltip("month_name:N", title="Calendar month"),
                        alt.Tooltip(
                            "daily_rentals:Q",
                            title="Average rentals per day",
                            format=",.0f",
                        ),
                    ],
                )
                .properties(height=320)
            )
            st.altair_chart(all_stations_bar_chart, width="stretch")

            def average_daily_by_rank_group(group_size, year=None):
                group_data = []
                group_order = []
                for group_start in range(0, len(all_station_names), group_size):
                    group_station_names = all_station_names[
                        group_start:group_start + group_size
                    ]
                    group_end = group_start + len(group_station_names)
                    group_label = f"Stations {group_start + 1}–{group_end}"
                    group_average = average_daily_by_calendar_month(
                        group_station_names,
                        year=year,
                    )
                    group_average["station_group"] = group_label
                    group_data.append(group_average)
                    group_order.append(group_label)
                return pd.concat(group_data, ignore_index=True), group_order

            st.subheader("Average Daily Rentals by 100-Station Rank Group")
            all_years_label = "All years (2017–2022)"
            selected_rank_year = st.selectbox(
                "Year",
                [all_years_label, *range(2017, 2023)],
                key="monthly_rank_group_year",
            )
            rank_year = (
                None if selected_rank_year == all_years_label else selected_rank_year
            )
            line_chart_data, station_group_order = average_daily_by_rank_group(
                100,
                year=rank_year,
            )
            month_order = (
                line_chart_data[
                    ["calendar_month", "month_name"]
                ]
                .drop_duplicates()
                .sort_values("calendar_month")["month_name"]
                .tolist()
            )
            st.caption(
                "Each line sums rentals for 100 consecutive active stations ranked by "
                "total rentals across 2017–2022 and adjusts for month length. "
                + (
                    "Showing the average across 2017–2022."
                    if rank_year is None
                    else f"Showing {rank_year}."
                )
            )
            line_chart = (
                alt.Chart(line_chart_data)
                .mark_line(point=True, strokeWidth=2.5)
                .encode(
                    x=alt.X(
                        "month_name:N",
                        title="Calendar month",
                        sort=month_order,
                    ),
                    y=alt.Y(
                        "daily_rentals:Q",
                        title="Average rentals per day",
                    ),
                    color=alt.Color(
                        "station_group:N",
                        title="Station rank group",
                        legend=alt.Legend(
                            orient="right",
                            labelLimit=0,
                            symbolLimit=len(station_group_order),
                        ),
                        scale=alt.Scale(domain=station_group_order),
                    ),
                    tooltip=[
                        alt.Tooltip("station_group:N", title="Station group"),
                        alt.Tooltip("month_name:N", title="Calendar month"),
                        alt.Tooltip(
                            "daily_rentals:Q",
                            title="Average rentals per day",
                            format=",.0f",
                        ),
                    ],
                )
                .properties(height=max(420, len(station_group_order) * 28))
            )
            st.altair_chart(line_chart, width="stretch")
            peak_calendar_month = average_daily_all_stations.loc[
                average_daily_all_stations["daily_rentals"].idxmax()
            ]
            show_key_finding(
                f"**Key finding:** {busiest_month['month']} had the highest "
                f"monthly rental total across active stations "
                f"({int(busiest_month['rental_count']):,} rentals). "
                f"{pd.Timestamp(year=2000, month=int(peak_calendar_month['calendar_month']), day=1).strftime('%B')} "
                f"is the peak season, averaged "
                f"{peak_calendar_month['daily_rentals']:,.0f} rentals per day."
            )

            st.subheader("Top Stations by Monthly Rental Count")
            st.caption(
                "Monthly active-station rental counts, 2017–2022; showing the 10 busiest stations."
            )
            plot_data = _top_monthly_stations(
                rentals,
                "rental_count",
                top_n=10,
            )
            station_order = station_totals.head(10)["station"].tolist()
            heatmap = (
                alt.Chart(plot_data)
                .mark_rect()
                .encode(
                    x=alt.X("month:N", title="Month", sort="ascending"),
                    y=alt.Y("station:N", title="Start station", sort=station_order),
                    color=alt.Color(
                        "rental_count:Q",
                        title="Number of rentals",
                        scale=alt.Scale(scheme="yelloworangered"),
                    ),
                    tooltip=[
                        alt.Tooltip("station:N", title="Start station"),
                        alt.Tooltip("month:N", title="Month"),
                        alt.Tooltip("rental_count:Q", title="Rentals", format=","),
                    ],
                )
                .properties(height=500)
            )
            st.altair_chart(heatmap, width="stretch")

            ranked_stations = station_totals.head(10).rename(columns={
                "rental_count": "Total rentals",
                "start_station_id": "Station ID",
                "start_station_name": "Start station",
            })
            ranked_stations.insert(0, "Rank", range(1, len(ranked_stations) + 1))
            st.dataframe(
                ranked_stations[
                    ["Rank", "Start station", "Station ID", "Total rentals"]
                ],
                hide_index=True,
                width="stretch",
            )

        st.divider()
        st.subheader("Top Stations by Monthly Rental Duration")
        st.caption("Monthly active-station ride duration, 2017–2022; showing the 10 busiest stations.")
        duration = load_monthly_station_duration()
        if duration.empty:
            st.info("No monthly duration data is available.")
        else:
            value_column = "total_duration_minutes"
            plot_data = _top_monthly_stations(
                duration,
                "ride_count",
                top_n=10,
            )
            station_totals = (
                plot_data.groupby(
                    ["start_station_id", "start_station_name", "station"],
                    as_index=False,
                )[value_column]
                .sum()
                .sort_values(
                    [value_column, "station"],
                    ascending=[False, True],
                )
            )
            station_order = station_totals.head(10)["station"].tolist()
            heatmap = (
                alt.Chart(plot_data)
                .mark_rect()
                .encode(
                    x=alt.X("month:N", title="Month", sort="ascending"),
                    y=alt.Y("station:N", title="Start station", sort=station_order),
                    color=alt.Color(
                        f"{value_column}:Q",
                        title="Total duration (minutes)",
                        scale=alt.Scale(scheme="viridis"),
                    ),
                    tooltip=[
                        alt.Tooltip("station:N", title="Start station"),
                        alt.Tooltip("month:N", title="Month"),
                        alt.Tooltip(
                            f"{value_column}:Q",
                            title="Total duration (minutes)",
                            format=".2f",
                        ),
                        alt.Tooltip("ride_count:Q", title="Rentals", format=","),
                    ],
                )
                .properties(height=500)
            )
            st.altair_chart(heatmap, width="stretch")

            ranked_stations = station_totals.head(10).rename(columns={
                "start_station_id": "Station ID",
                "start_station_name": "Start station",
                value_column: "Total duration (minutes)",
            })
            ranked_stations.insert(0, "Rank", range(1, len(ranked_stations) + 1))
            st.dataframe(
                ranked_stations[
                    [
                        "Rank",
                        "Start station",
                        "Station ID",
                        "Total duration (minutes)",
                    ]
                ],
                hide_index=True,
                width="stretch",
            )


def render_low_rides():
    st.header("Lowest-Demand Stations")
    
    st.caption(
        "Bottom 40 stations ranked by active-day ride demand from 2017–2022. Measures total ride volume—chronically quiet stations with too few daily trips to justify their dock capacity for downsizing or relocation."
    )

    try:
        low_rides_summary = load_bottom_40_stations()
    except Exception as exc:
        st.error(f"Could not load the low-demand station analysis: {exc}")
        low_rides_summary = None

    if low_rides_summary is not None and not low_rides_summary.empty:
        bottom_station_names = low_rides_summary["station_name"].tolist()
        low_rides_tabs = st.tabs([
            "Capacity Quadrant",
            "Flow and Stress",
            "Hourly Net Flow",
            "Raw Data",
        ], on_change="rerun")

        if low_rides_tabs[0].open:
            with low_rides_tabs[0]:
                st.subheader("Capacity Quadrant")
                low_rides_periods = load_low_rides_period_profiles(
                    tuple(bottom_station_names)
                )
                if low_rides_periods is not None and not low_rides_periods.empty:
                    utilization = low_rides_periods[
                        low_rides_periods["period"] == "All Days"
                    ].copy()
                    utilization = utilization[
                        utilization["dock_count"].fillna(0) > 0
                    ].copy()

                    if not utilization.empty:
                        utilization["dep_util_pct"] = (
                            utilization["dep_max_hourly"] / utilization["dock_count"] * 100
                        )
                        utilization["arr_util_pct"] = (
                            utilization["arr_max_hourly"] / utilization["dock_count"] * 100
                        )

                        fig = go.Figure(
                            go.Scatter(
                                x=utilization["dep_util_pct"],
                                y=utilization["arr_util_pct"],
                                mode="markers",
                                marker={
                                    "size": utilization["dock_count"],
                                    "sizemode": "area",
                                    "sizeref": (
                                        2 * utilization["dock_count"].max() / (40 ** 2)
                                    ),
                                    "color": utilization["dep_util_pct"],
                                    "colorscale": "RdYlGn",
                                    "showscale": True,
                                    "colorbar": {"title": "Departure<br>utilization %"},
                                    "line": {"width": 1, "color": "black"},
                                },
                                text=utilization["station_name"],
                                customdata=utilization[[
                                    "dock_count", "dep_max_hourly", "arr_max_hourly",
                                    "dep_util_pct", "arr_util_pct",
                                ]].values,
                                hovertemplate=(
                                    "<b>%{text}</b><br>"
                                    "Departure Utilization: %{customdata[3]:.1f}% (max hourly %{customdata[1]})<br>"
                                    "Arrival Utilization: %{customdata[4]:.1f}% (max hourly %{customdata[2]})<br>"
                                    "Dock Count: %{customdata[0]}<extra></extra>" #add dock count to hover template
                                ),
                            )
                        )
                        # --- NEW CODE: Add shaded rectangle ---
                        fig.add_shape(
                            type="rect",
                            x0=0,
                            y0=0,
                            x1=50,
                            y1=50,
                            fillcolor="rgba(231, 76, 60, 0.15)",  # Light red/pink
                            line_width=0,
                            layer="below",  # Keeps it behind the bubbles
                        )
                        # --- NEW CODE: Add the text annotation ---
                        fig.add_annotation(
                            x=15,  # Center of the shaded box
                            y=8,  # Positioned towards the bottom
                            text="<b>Low Utilization Zone</b><br>(Excess Docks)",
                            showarrow=False,
                            font=dict(color="#B03A2E", size=13), # Dark red text
                            align="center",
                        )
                        fig.add_hline(
                            y=50,
                            line_dash="dash",
                            line_color="gray",
                            annotation_text="50% arrival capacity",
                        )
                        fig.add_vline(
                            x=50,
                            line_dash="dash",
                            line_color="gray",
                            annotation_text="50% departure capacity",
                        )
                        fig.update_layout(
                            height=400,
                            margin=dict(t=40, b=40), # Reduces top/bottom whitespace
                            xaxis_title="Peak departure utilization (% of docks)",
                            yaxis_title="Peak arrival utilization (% of docks)",
                            xaxis=dict(range=[0, 100], showgrid=False, dtick=20), # add range to x-axis to ensure it goes from 0 to 100
                            yaxis=dict(range=[0, 100], showgrid=False, dtick=20), # add range to y-axis to ensure it goes from 0 to 100
                        )
                        st.plotly_chart(fig, width="stretch")
                        low_utilization = utilization.loc[
                            (utilization["dep_util_pct"] < 50)
                            & (utilization["arr_util_pct"] < 50)
                        ]
                        peak_load = utilization.assign(
                            peak_util_pct=utilization[
                                ["dep_util_pct", "arr_util_pct"]
                            ].max(axis=1)
                        ).sort_values("peak_util_pct").iloc[-1]
                        lowest_dep_station = utilization.sort_values("dep_util_pct").iloc[0]
                        show_key_finding(
                            f"**Key finding:** {len(low_utilization)} of "
                            f"{len(utilization)} stations stay below 50% of dock "
                            "capacity at peak for both arrivals and departures. "
                            f"{peak_load['station_name']} has the highest peak "
                            f"utilization ({peak_load['peak_util_pct']:.1f}%)."
                            f"Meanwhile, {lowest_dep_station['station_name']} has the "
                            f"lowest peak departure utilization at {lowest_dep_station['dep_util_pct']:.1f}%. "
                            f" **Reviewing the capacity and flow data** for these stations can help identify **opportunities for optimization.**"
                        )
                    else:
                        st.info("No dock capacity data is available for the bottom 40 stations.")
                else:
                    st.info("No 2022 capacity profiles are available.")

        if low_rides_tabs[1].open:
            with low_rides_tabs[1]:
                st.subheader("Flow and Stress")
                low_rides_periods = load_low_rides_period_profiles(
                    tuple(bottom_station_names)
                )
                if low_rides_periods is not None and not low_rides_periods.empty:
                    flow = low_rides_periods[
                        low_rides_periods["period"] == "All Days"
                    ].copy()
                    if not flow.empty:
                        max_daily = max(
                            float(flow["dep_avg_daily"].max()),
                            float(flow["arr_avg_daily"].max()),
                        )
                        max_peak_hourly = max(
                            float(flow["dep_max_hourly"].max()),
                            float(flow["arr_max_hourly"].max()),
                        )
                        fig = make_subplots(
                            rows=1,
                            cols=2,
                            subplot_titles=("Average daily rides", "Peak hourly rides"),
                        )
                        fig.add_trace(
                            go.Scatter(
                                x=flow["dep_avg_daily"],
                                y=flow["arr_avg_daily"],
                                mode="markers",
                                marker={
                                    "size": flow["dock_count"].fillna(10) * 1.5,
                                    "color": "#5DADE2",
                                    "line": {"width": 1, "color": "black"},
                                },
                                text=flow["station_name"],
                                customdata=flow[["dock_count"]], # add dock_count to customdata for hovertemplate
                                hovertemplate="<b>%{text}</b><br>Departures: %{x:.1f}<br>Arrivals: %{y:.1f}<br>Dock Count: %{customdata[0]}<extra></extra>",
                            ),
                            row=1,
                            col=1,
                        )
                        fig.add_trace(
                            go.Scatter(
                                x=[0, max_daily],
                                y=[0, max_daily],
                                mode="lines",
                                line={"color": "black", "dash": "dash"},
                                showlegend=False,
                            ),
                            row=1,
                            col=1,
                        )
                        fig.add_trace(
                            go.Scatter(
                                x=flow["dep_max_hourly"],
                                y=flow["arr_max_hourly"],
                                mode="markers",
                                marker={
                                    "size": flow["dock_count"].fillna(10) * 1.5,
                                    "color": "#E74C3C",
                                    "line": {"width": 1, "color": "black"},
                                },
                                text=flow["station_name"],
                                customdata=flow[["dock_count"]].values,
                                hovertemplate="<b>%{text}</b><br>Departures: %{x}<br>Arrivals: %{y}<br>Dock Count: %{customdata[0]}<extra></extra>",
                            ),
                            row=1,
                            col=2,
                        )
                        fig.add_trace(
                            go.Scatter(
                                x=[0, max_peak_hourly],
                                y=[0, max_peak_hourly],
                                mode="lines",
                                line={"color": "red", "dash": "dash"},
                                showlegend=False,
                                hoverinfo="skip",
                            ),
                            row=1,
                            col=2,
                            )                        
                        fig.update_layout(height=350, margin=dict(t=50, b=40, l=40, r=40), showlegend=False)
                        fig.update_xaxes(title_text="Average departures", row=1, col=1)
                        fig.update_yaxes(title_text="Average arrivals", row=1, col=1)
                        fig.update_xaxes(title_text="Peak departures", row=1, col=2)
                        fig.update_yaxes(title_text="Peak arrivals", row=1, col=2)
                        st.plotly_chart(fig, width="stretch")
                        net_daily = flow["dep_avg_daily"] - flow["arr_avg_daily"]
                        net_departure_stations = int((net_daily > 0).sum())
                        peak_hourly_station = flow.assign(
                            peak_hourly=lambda data: data[
                                ["dep_max_hourly", "arr_max_hourly"]
                            ].max(axis=1)
                        ).sort_values("peak_hourly").iloc[-1]
                        show_key_finding(
                            f"**Key finding:** {net_departure_stations} of {len(flow)} "
                            "stations average more daily departures than arrivals. "
                            f"Consider reviewing the **flow and capacity** data for these stations to identify **potential rebalancing needs.** "
                            "\n"
                            f"*If departures consistently exceed arrivals, more bikes may need to be added to the station or rebalancing may be required.* "
                            "\n\n"
                            f"**{peak_hourly_station['station_name']}** has the largest "
                            f"single-hour flow ({int(peak_hourly_station['peak_hourly'])} bikes)."
                        )
                else:
                    st.info("No 2022 flow profiles are available.")

        if low_rides_tabs[2].open:
            with low_rides_tabs[2]:
                st.subheader("Hourly Net Flow")
                low_rides_hourly = load_low_rides_hourly_profiles(
                    tuple(bottom_station_names)
                )
                if low_rides_hourly is not None and not low_rides_hourly.empty:
                    heat_data = low_rides_hourly[
                        low_rides_hourly["hour"].between(6, 23)
                    ].copy()
                    heat_data["net_flow_index"] = (
                        heat_data["avg_dep"] - heat_data["avg_arr"]
                    ) / (
                        heat_data["avg_dep"] + heat_data["avg_arr"]
                    )
                    heat_data["net_flow_index"] = heat_data["net_flow_index"].fillna(0)
                    pivot = heat_data.pivot(
                        index="station_name",
                        columns="hour",
                        values="net_flow_index",
                    ).fillna(0)

                    fig = go.Figure(
                        go.Heatmap(
                            z=pivot.values,
                            x=pivot.columns,
                            y=pivot.index,
                            colorscale=[
                                [0.0, "#E74C3C"],
                                [0.5, "#FFFFFF"],
                                [1.0, "#3498DB"],
                            ],
                            zmin=-1,
                            zmax=1,
                            zmid=0,
                            hovertemplate=(
                                "Station: %{y}<br>"
                                "Hour: %{x}:00<br>"
                                "Net flow index: %{z:.2f}"
                                "<extra></extra>"
                            ),
                        )
                    )
                    fig.update_layout(
                        height=800,
                        title="Hourly net flow index",
                        xaxis_title="Hour of day",
                        yaxis_title="Station",
                        margin={"l": 150},
                    )
                    st.plotly_chart(fig, width="stretch")
                    active_heat = heat_data.loc[
                        (heat_data["avg_dep"] + heat_data["avg_arr"]) > 0
                    ]
                    if not active_heat.empty:
                        strongest_source = active_heat.loc[
                            active_heat["net_flow_index"].idxmax()
                        ]
                        strongest_sink = active_heat.loc[
                            active_heat["net_flow_index"].idxmin()
                        ]
                        show_key_finding(
                            "**Key finding:** The strongest departure-heavy period is "
                            f"**{strongest_source['station_name']}** at "
                            f"{int(strongest_source['hour']):02d}:00 "
                            f"(index {strongest_source['net_flow_index']:.2f}); "
                            "the strongest arrival-heavy period is "
                            f"**{strongest_sink['station_name']}** at "
                            f"{int(strongest_sink['hour']):02d}:00 "
                            f"(index {strongest_sink['net_flow_index']:.2f})."
                        )
                else:
                    st.info("No 2022 hourly profiles are available.")

        if low_rides_tabs[3].open:
            with low_rides_tabs[3]:
                st.subheader("Raw Data")
                st.dataframe(
                    low_rides_summary,
                    width="stretch",
                    hide_index=True,
                )
    else:
        st.info("No low-demand station data is available.")


def render_missing_bikes():
    st.header("Missing Bikes")
    st.subheader("Missing Bike Investigation")

    missing_tabs = st.tabs([
        "Overview",
        "Yearly Analysis",
        "Monthly Analysis",
        "Bike IDs Deepdive",
        "Bike Station Correlation",
    ], on_change="rerun")

    if missing_tabs[0].open:
        with missing_tabs[0]:
            st.subheader("Missing Bike IDs")
            missing_annual = load_missing_bike_annual()
            missing_end = load_missing_bike_end_stations()

            if missing_annual.empty:
                st.info("No hire records were found for 2017–2022.")
            else:
                total_hires = int(missing_annual["total_hires"].sum())
                missing_bike_ids = int(
                    missing_annual["missing_bike_id_hires"].sum()
                )
                missing_id_share = 100 * missing_bike_ids / total_hires
                c1, c2, c3 = st.columns(3)
                c1.metric("Total hires", f"{total_hires:,}")
                c2.metric("Missing bike IDs", f"{missing_bike_ids:,}")
                c3.metric("Missing ID share", f"{missing_id_share:.6f}%")

            st.markdown("**Missing bike IDs by year**")
            if not missing_annual.empty:
                st.dataframe(
                    missing_annual.rename(columns={
                        "year": "Year",
                        "total_hires": "Total hires",
                        "missing_bike_id_hires": "Missing bike IDs",
                        "pct_missing_bike_id": "Missing ID share (%)",
                    }),
                    hide_index=True,
                    width="stretch",
                )

                annual_chart = (
                    alt.Chart(missing_annual)
                    .mark_bar(color="#2563EB")
                    .encode(
                        x=alt.X("year:O", title="Start year"),
                        y=alt.Y(
                            "missing_bike_id_hires:Q",
                            title="Missing bike IDs",
                        ),
                        tooltip=[
                            alt.Tooltip("year:O", title="Year"),
                            alt.Tooltip(
                                "missing_bike_id_hires:Q",
                                title="Missing bike IDs",
                                format="d",
                            ),
                            alt.Tooltip(
                                "pct_missing_bike_id:Q",
                                title="Missing ID share (%)",
                                format=".6f",
                            ),
                        ],
                    )
                    .properties(height=260)
                )
                st.altair_chart(annual_chart, width="stretch")
                total_missing = int(missing_annual["missing_bike_id_hires"].sum())
                if total_missing:
                    highest_missing_year = missing_annual.loc[
                        missing_annual["missing_bike_id_hires"].idxmax()
                    ]
                    show_key_finding(
                        f"**Key finding:** {total_missing:,} hires had missing bike "
                        f"IDs; the most were in {int(highest_missing_year['year'])} "
                        f"({int(highest_missing_year['missing_bike_id_hires']):,})."
                        "\n\n"
                        f"*Missing bike IDs can occur when a hire record is incomplete or "
                        "when a bike is not properly registered in the system.*"
                        "\n\n"
                        f"Since most missing bike IDs were in {int(highest_missing_year['year'])}, "
                        "it may be beneficial to review the registration and tracking processes for those years."
                    )
                else:
                    show_key_finding("**Key finding:** No missing bike IDs were found in 2017–2022.")

            st.markdown("**End stations for hires with missing bike IDs**")
            if missing_end.empty:
                st.info("No hires with missing bike IDs were found.")
            else:
                st.dataframe(
                    missing_end.rename(columns={
                        "end_station_name": "End station",
                        "missing_bike_id_hires": "Missing-ID hires",
                        "pct_of_missing_bike_id_hires": "Share (%)",
                    }),
                    hide_index=True,
                    width="stretch",
                )

    if missing_tabs[1].open:
        with missing_tabs[1]:
            st.subheader("Unreturned by Year")
            unreturned_annual = load_unreturned_annual()
            if unreturned_annual.empty:
                st.info("No 2017–2022 hire data is available.")
            else:
                chart = (
                    alt.Chart(unreturned_annual)
                    .mark_bar(color="#4472C4")
                    .encode(
                        x=alt.X("year:O", title="Start year"),
                        y=alt.Y("unreturned_hires:Q", title="Unreturned hires"),
                        tooltip=[
                            alt.Tooltip("year:O", title="Year"),
                            alt.Tooltip(
                                "unreturned_hires:Q",
                                title="Unreturned hires",
                                format="d",
                            ),
                            alt.Tooltip(
                                "pct_unreturned:Q",
                                title="Share of hires (%)",
                                format=".4f",
                            ),
                            alt.Tooltip(
                                "yoy_change_pct:Q",
                                title="YoY change (%)",
                                format=".1f",
                            ),
                        ],
                    )
                    .properties(height=340)
                )
                st.altair_chart(chart, width="stretch")
                peak_year = unreturned_annual.loc[
                    unreturned_annual["unreturned_hires"].idxmax()
                ]
                show_key_finding(
                    f"**Key finding:** Unreturned hires peaked in "
                    f"{int(peak_year['year'])} at "
                    f"{int(peak_year['unreturned_hires']):,}; "
                    f"{int((unreturned_annual['unreturned_hires'] == 0).sum())} "
                    "years had none."
                )
                st.dataframe(
                    unreturned_annual.rename(columns={
                        "year": "Year",
                        "total_hires": "Total hires",
                        "unreturned_hires": "Unreturned hires",
                        "pct_unreturned": "Unreturned share (%)",
                        "yoy_change_hires": "YoY change (hires)",
                        "yoy_change_pct": "YoY change (%)",
                    }),
                    hide_index=True,
                    width="stretch",
                )
                st.caption(
                    "Unreturned means no recorded end-station name was available."
                )

    if missing_tabs[2].open:
        with missing_tabs[2]:
            st.subheader("2017 Monthly Pattern")
            unreturned_monthly = load_unreturned_monthly()
            if unreturned_monthly.empty:
                st.info("No 2017 monthly data is available.")
            else:
                total_hires = int(unreturned_monthly["total_hires"].sum())
                total_unreturned = int(unreturned_monthly["unreturned_hires"].sum())
                c1, c2, c3 = st.columns(3)
                c1.metric("2017 total hires", f"{total_hires:,}")
                c2.metric("2017 Unreturned hires", f"{total_unreturned:,}")
                c3.metric(
                    "Unreturned share",
                    f"{100 * total_unreturned / total_hires:.4f}%",
                )

                count_chart = (
                    alt.Chart(unreturned_monthly)
                    .mark_bar(color="#4472C4")
                    .encode(
                        x=alt.X(
                            "month:N",
                            sort=[
                                "Jan", "Feb", "Mar", "Apr", "May", "Jun",
                                "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
                            ],
                            title="2017 month",
                        ),
                        y=alt.Y("unreturned_hires:Q", title="Unreturned hires"),
                        tooltip=[
                            alt.Tooltip("month:N", title="Month"),
                            alt.Tooltip(
                                "unreturned_hires:Q",
                                title="Unreturned hires",
                                format="d",
                            ),
                            alt.Tooltip(
                                "pct_unreturned:Q",
                                title="Unreturned share (%)",
                                format=".4f",
                            ),
                        ],
                    )
                    .properties(height=330)
                )
                st.altair_chart(count_chart, width="stretch")
                peak_month = unreturned_monthly.loc[
                    unreturned_monthly["unreturned_hires"].idxmax()
                ]
                show_key_finding(
                    f"**Key finding:** {peak_month['month']} had the most "
                    f"Unreturned hires in 2017 ({int(peak_month['unreturned_hires']):,}, "
                    f"{peak_month['pct_unreturned']:.4f}% of that month's hires)."
                )

                mom_chart = (
                    alt.Chart(unreturned_monthly)
                    .mark_bar()
                    .encode(
                        x=alt.X(
                            "month:N",
                            sort=[
                                "Jan", "Feb", "Mar", "Apr", "May", "Jun",
                                "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
                            ],
                            title="2017 month",
                        ),
                        y=alt.Y("mom_change_pct:Q", title="MoM change (%)"),
                        color=alt.condition(
                            alt.datum.mom_change_pct >= 0,
                            alt.value("#2a9d8f"),
                            alt.value("#e76f51"),
                        ),
                    )
                    .properties(height=220)
                )
                st.altair_chart(mom_chart, width="stretch")
                month_changes = unreturned_monthly.dropna(
                    subset=["mom_change_hires"]
                )
                if not month_changes.empty:
                    largest_change = month_changes.loc[
                        month_changes["mom_change_hires"].abs().idxmax()
                    ]
                    show_key_finding(
                        f"**Key finding:** The largest month-to-month change was "
                        f"{int(largest_change['mom_change_hires']):+,} hires in "
                        f"{largest_change['month']} versus the prior month."
                        "\n\n" \
                        "Here we narrow down the missing bike investigation to the **June–July 2017** period, which had the largest month-to-month change in Unreturned hires."
                    )

    if missing_tabs[3].open:
        with missing_tabs[3]:
            st.subheader("June-July 2017")
            bike_summary = load_unreturned_bike_summary()
            if bike_summary.empty:
                st.info("No Unreturned hires were found for June-July 2017.")
            else:
                known = bike_summary[bike_summary["bike_id"].notna()].copy()
                missing_count = int(
                    bike_summary.loc[
                        bike_summary["bike_id"].isna(), "unreturned_hires"
                    ].sum()
                ) if bike_summary["bike_id"].isna().any() else 0
                total_unreturned = int(bike_summary["unreturned_hires"].sum())

                c1, c2, c3 = st.columns(3)
                c1.metric("Unreturned hires", f"{total_unreturned:,}")
                c2.metric("Distinct known bike IDs", f"{known['bike_id'].nunique():,}")
                c3.metric("Missing bike IDs", f"{missing_count:,}")

                bucket_summary = (
                    known.groupby("bike_id_thousand", as_index=False)
                    .agg(
                        unreturned_hires=("unreturned_hires", "sum"),
                        distinct_bike_ids=("bike_id", "nunique"),
                    )
                    .sort_values("bike_id_thousand")
                )
                bucket_summary["bike_id_range"] = bucket_summary[
                    "bike_id_thousand"
                ].map(lambda value: f"{int(value)}-{int(value) + 999}")
                bucket_summary["pct_of_total_unreturned"] = (
                    100 * bucket_summary["unreturned_hires"] / total_unreturned
                ).round(2)

                bucket_chart = (
                    alt.Chart(bucket_summary)
                    .mark_line(point=True, color="#4472C4")
                    .encode(
                        x=alt.X(
                            "bike_id_range:N",
                            sort=bucket_summary["bike_id_range"].tolist(),
                            title="Bike ID range",
                            axis=alt.Axis(labelAngle=-45),
                        ),
                        y=alt.Y(
                            "unreturned_hires:Q",
                            title="Unreturned hire records",
                        ),
                        tooltip=[
                            alt.Tooltip("bike_id_range:N", title="Bike ID range"),
                            alt.Tooltip(
                                "distinct_bike_ids:Q",
                                title="Distinct bike IDs",
                                format="d",
                            ),
                            alt.Tooltip(
                                "unreturned_hires:Q",
                                title="Unreturned hire records",
                                format="d",
                            ),
                            alt.Tooltip(
                                "pct_of_total_unreturned:Q",
                                title="Share of all unreturned hires",
                                format=".2f",
                            ),
                        ],
                    )
                    .properties(height=330)
                )
                st.altair_chart(bucket_chart, width="stretch")
                largest_bucket = bucket_summary.loc[
                    bucket_summary["unreturned_hires"].idxmax()
                ]
                show_key_finding(
                    f"**Key finding:** We consider if Bike IDs of a certain range may be causing the missing id issue."
                    "\n\n"
                    f"Results show little to no correlation between the number of Unreturned hires and the range of Bike IDs. "
                    "\n\n"
                    f"However, bike IDs in the "
                    f"**{largest_bucket['bike_id_range']}** range account for the most "
                    f"Unreturned hire records ({int(largest_bucket['unreturned_hires']):,}, "
                    f"{largest_bucket['pct_of_total_unreturned']:.2f}% of all records)."

                )
                st.dataframe(
                    bucket_summary.rename(columns={
                        "bike_id_range": "Bike ID range",
                        "distinct_bike_ids": "Distinct bike IDs",
                        "unreturned_hires": "Unreturned hires",
                        "pct_of_total_unreturned": "Share of unreturned hires (%)",
                    }).drop(columns="bike_id_thousand"),
                    hide_index=True,
                    width="stretch",
                )

                st.markdown("**Top 10 bike IDs**")
                top_bike_ids = known.head(10)
                st.dataframe(
                    top_bike_ids.rename(columns={
                        "bike_id": "Bike ID",
                        "unreturned_hires": "Unreturned hires",
                    }).drop(columns="bike_id_thousand"),
                    hide_index=True,
                    width="stretch",
                )
                if not top_bike_ids.empty:
                    leading_bike = top_bike_ids.iloc[0]
                    top_ten_share = (
                        top_bike_ids["unreturned_hires"].sum()
                        / total_unreturned
                        * 100
                    )
                    show_key_finding(
                        f"**Key finding:** Bike ID {int(leading_bike['bike_id'])} "
                        f"has the most unreturned hires ({int(leading_bike['unreturned_hires']):,}) "
                        f"among known IDs. The top {len(top_bike_ids)} bike IDs account "
                        f"for {top_ten_share:.2f}% of all unreturned hires in June–July 2017."
                    )

    if missing_tabs[4].open:
        with missing_tabs[4]:
            st.subheader("Top Bike Stations")
            station_breakdown = load_top_unreturned_stations()
            if station_breakdown.empty:
                st.info("No known bike IDs with Unreturned hires were found.")
            else:
                bikes = station_breakdown.groupby("bike_id").agg(
                    station_count=("start_station_name", "nunique"),
                )
                multiple_station_count = int((bikes["station_count"] > 1).sum())
                st.caption(
                    f"{multiple_station_count} of the 10 top bike IDs have hires "
                    "recorded at multiple named start stations."
                )
                st.dataframe(
                    station_breakdown.rename(columns={
                        "bike_rank": "Bike rank",
                        "bike_id": "Bike ID",
                        "total_unreturned_hires": "Bike Unreturned hires",
                        "start_station_name": "Start station",
                        "unreturned_hires_from_station": "Hires from station",
                        "pct_of_bike_unreturned_hires": "Share of bike hires (%)",
                    }),
                    hide_index=True,
                    width="stretch",
                )
                station_totals = (
                    station_breakdown.dropna(subset=["start_station_name"])
                    .groupby("start_station_name", as_index=False)
                    .agg(
                        unreturned_hires=("unreturned_hires_from_station", "sum"),
                        bike_count=("bike_id", "nunique"),
                    )
                    .sort_values(
                        ["unreturned_hires", "start_station_name"],
                        ascending=[False, True],
                    )
                )
                if not station_totals.empty:
                    leading_station = station_totals.iloc[0]
                    top_bike_hires = station_breakdown.drop_duplicates(
                        "bike_id"
                    )["total_unreturned_hires"].sum()
                    station_share = (
                        leading_station["unreturned_hires"] / top_bike_hires * 100
                    )
                    show_key_finding(
                        f"**Key finding:** Little to no correlation was found between the number of Unreturned hires and the start stations of the top 10 bike IDs."
                        "\n\n"
                        f"**More evidence is showing common Bike IDs that are causing the missing id issue.**"
                        "\n\n"
                        f"**Reviewing these bike IDs** and their associated start stations may **help identify patterns or issues** in the bike hire system."
                    )
                else:
                    show_key_finding(
                        "**Key finding:** No named start stations were recorded for "
                        "the 10 bikes with the most unreturned hires."
                    )


def main():
    st.set_page_config(layout="wide")
    st.markdown(
        """
        <style>
        [data-testid="stMainBlockContainer"] {
            max-width: 100%;
            padding-left: 10rem;
            padding-right: 10rem;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    with st.container(border=True):
        st.title("London Bikes: Demand, Rebalancing & Dock Utilisation (2017–2022)")

    with st.sidebar.expander("Navigation", expanded=True):
        section = st.radio(
            "Dashboard section",
            options=[
                "Executive Summary",
                "Network & Demand",
                "Peak-Hour Rebalancing",
                "Lowest-Demand Stations",
                "Data Quality & Risk: Missing Bikes",
            ],
            index=0,
            key="dashboard_section_list",
            label_visibility="collapsed",
        )

    if section == "Executive Summary":
        render_summary()
    elif section == "Network & Demand":
        render_overview()
    elif section == "Peak-Hour Rebalancing":
        render_rebalancing()
    elif section == "Lowest-Demand Stations":
        render_low_rides()
    elif section == "Data Quality & Risk: Missing Bikes":
        render_missing_bikes()
    else:
        render_summary()


main()
