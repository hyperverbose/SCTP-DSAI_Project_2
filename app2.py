import math
import os
import pydeck as pdk
import streamlit as st
import altair as alt
import importlib
from google.api_core.exceptions import Forbidden, NotFound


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


def show_key_finding(message):
    with st.container(border=True):
        st.markdown(message)


@st.cache_resource
def get_client():
    return bigquery.Client(project=PROJECT, location="EU")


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
        ds.docks_count,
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
    dock_counts AS (
        SELECT name AS station_name, docks_count
        FROM `{PROJECT}.{DATASET}.dim_stations`
    )
    SELECT
        c.station_name,
        c.period_group AS period,
        ANY_VALUE(d.docks_count) AS docks_count,
        ROUND(SAFE_DIVIDE(SUM(c.departures), COUNT(DISTINCT c.day)), 1) AS dep_avg_daily,
        ROUND(SAFE_DIVIDE(SUM(c.arrivals), COUNT(DISTINCT c.day)), 1) AS arr_avg_daily,
        MAX(c.departures) AS dep_max_hourly,
        MAX(c.arrivals) AS arr_max_hourly
    FROM combined c
    LEFT JOIN dock_counts d USING (station_name)
    GROUP BY c.station_name, c.period_group
    """
    cfg = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ArrayQueryParameter("station_names", "STRING", station_names)
        ]
    )
    return get_client().query(sql, job_config=cfg).to_dataframe()


@st.cache_data(ttl=3600)
def load_morning_rebalancing():
    sql = rf"""
    SELECT
        r.station_key,
        r.station_name AS station,
        r.avg_morning_net_outflow AS avg_net_departures,
        r.pct_mornings_with_net_outflow,
        r.dock_count,
        r.net_outflow_pct_of_capacity
    FROM `{PROJECT}.{DATASET}.weekday_morning_rebalancing` AS r
    WHERE r.avg_morning_net_outflow > 0
      AND EXISTS (
          SELECT 1
          FROM `{PROJECT}.{DATASET}.dim_stations` AS d
          WHERE NULLIF(
              REGEXP_REPLACE(REGEXP_REPLACE(TRIM(d.name), r'\s+', ' '), r'\s+,', ','),
              ''
          ) = NULLIF(
              REGEXP_REPLACE(REGEXP_REPLACE(TRIM(r.station_name), r'\s+', ' '), r'\s+,', ','),
              ''
          )
      )
    ORDER BY r.avg_morning_net_outflow DESC, r.station_key
    LIMIT 20
    """
    return get_client().query(sql).to_dataframe()


@st.cache_data(ttl=3600)
def load_morning_hourly_flows(station_key):
    sql = f"""
    WITH hourly AS (
        SELECT station_key, london_date, london_hour, departures, arrivals
        FROM `{PROJECT}.{DATASET}.station_hourly_flows`
    ),
    station_period AS (
        SELECT MIN(london_date) AS first_date, MAX(london_date) AS last_date
        FROM hourly
        WHERE station_key = @station_key
    ),
    weekday_dates AS (
        SELECT DISTINCT h.london_date
        FROM hourly AS h
        CROSS JOIN station_period AS p
        WHERE h.london_date BETWEEN p.first_date AND p.last_date
          AND EXTRACT(DAYOFWEEK FROM h.london_date) BETWEEN 2 AND 6
    )
    SELECT
        peak_hour AS london_hour,
        SAFE_DIVIDE(
            SUM(COALESCE(h.departures, 0)), COUNT(DISTINCT d.london_date)
        ) AS avg_departures,
        SAFE_DIVIDE(
            SUM(COALESCE(h.arrivals, 0)), COUNT(DISTINCT d.london_date)
        ) AS avg_arrivals
    FROM weekday_dates AS d
    CROSS JOIN UNNEST([7, 8, 9]) AS peak_hour
    LEFT JOIN hourly AS h
        ON h.station_key = @station_key
       AND h.london_date = d.london_date
       AND h.london_hour = peak_hour
    GROUP BY peak_hour
    ORDER BY peak_hour
    """
    job_config = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ScalarQueryParameter("station_key", "STRING", station_key)
        ]
    )
    return get_client().query(sql, job_config=job_config).to_dataframe()


@st.cache_data(ttl=3600)
def load_evening_rebalancing():
    sql = rf"""
    SELECT
        r.station_key,
        r.station_name AS station,
        -r.avg_evening_net_outflow AS avg_net_arrivals,
        r.pct_evenings_with_net_inflow,
        r.dock_count,
        r.weekday_evenings
    FROM `{PROJECT}.{DATASET}.weekday_evening_rebalancing` AS r
    WHERE r.avg_evening_net_outflow < 0
      AND EXISTS (
          SELECT 1
          FROM `{PROJECT}.{DATASET}.dim_stations` AS d
          WHERE NULLIF(
              REGEXP_REPLACE(REGEXP_REPLACE(TRIM(d.name), r'\s+', ' '), r'\s+,', ','),
              ''
          ) = NULLIF(
              REGEXP_REPLACE(REGEXP_REPLACE(TRIM(r.station_name), r'\s+', ' '), r'\s+,', ','),
              ''
          )
      )
    ORDER BY avg_net_arrivals DESC, r.station_key
    LIMIT 20
    """
    return get_client().query(sql).to_dataframe()


@st.cache_data(ttl=3600)
def load_daily_morning_flows(station_key):
    sql = f"""
    WITH hourly AS (
        SELECT station_key, london_date, london_hour, departures, arrivals
        FROM `{PROJECT}.{DATASET}.station_hourly_flows`
        WHERE london_date >= DATE '2021-01-01'
          AND london_date < DATE '2023-01-01'
    ),
    station_period AS (
        SELECT MIN(london_date) AS first_date, MAX(london_date) AS last_date
        FROM hourly
        WHERE station_key = @station_key
    ),
    observed_weekdays AS (
        SELECT DISTINCT h.london_date
        FROM hourly AS h
        CROSS JOIN station_period AS p
        WHERE h.london_date BETWEEN p.first_date AND p.last_date
          AND EXTRACT(DAYOFWEEK FROM h.london_date) BETWEEN 2 AND 6
    ),
    morning_flows AS (
        SELECT
            london_date,
            SUM(departures) - SUM(arrivals) AS net_departures
        FROM hourly
        WHERE station_key = @station_key
          AND london_hour BETWEEN 7 AND 9
        GROUP BY london_date
    )
    SELECT
        d.london_date,
        EXTRACT(YEAR FROM d.london_date) AS year,
        COALESCE(m.net_departures, 0) AS net_departures
    FROM observed_weekdays AS d
    LEFT JOIN morning_flows AS m USING (london_date)
    ORDER BY london_date
    """

    job_config = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ScalarQueryParameter("station_key", "STRING", station_key)
        ]
    )
    return get_client().query(sql, job_config=job_config).to_dataframe()


@st.cache_data(ttl=3600)
def load_evening_hourly_flows(station_key):
    sql = f"""
    WITH hourly AS (
        SELECT station_key, london_date, london_hour, departures, arrivals
        FROM `{PROJECT}.{DATASET}.station_hourly_flows`
        WHERE EXTRACT(YEAR FROM london_date) IN (2021, 2022)
    ),
    station_period AS (
        SELECT MIN(london_date) AS first_date, MAX(london_date) AS last_date
        FROM hourly
        WHERE station_key = @station_key
    ),
    observed_weekdays AS (
        SELECT DISTINCT h.london_date
        FROM hourly AS h
        CROSS JOIN station_period AS p
        WHERE h.london_date BETWEEN p.first_date AND p.last_date
          AND EXTRACT(DAYOFWEEK FROM h.london_date) BETWEEN 2 AND 6
    ),
    evening_flows AS (
        SELECT
            london_date,
            london_hour,
            SUM(arrivals) AS arrivals,
            SUM(departures) AS departures
        FROM hourly
        WHERE station_key = @station_key
          AND london_hour BETWEEN 17 AND 19
        GROUP BY london_date, london_hour
    )
    SELECT
        d.london_date,
        EXTRACT(YEAR FROM d.london_date) AS year,
        peak_hour AS london_hour,
        COALESCE(e.arrivals, 0) AS arrivals,
        COALESCE(e.departures, 0) AS departures
    FROM observed_weekdays AS d
    CROSS JOIN UNNEST([17, 18, 19]) AS peak_hour
    LEFT JOIN evening_flows AS e
        ON e.london_date = d.london_date
       AND e.london_hour = peak_hour
    ORDER BY d.london_date, peak_hour
    """

    job_config = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ScalarQueryParameter("station_key", "STRING", station_key)
        ]
    )
    return get_client().query(sql, job_config=job_config).to_dataframe()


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
def load_monthly_station_duration():
    sql = """
    SELECT
        FORMAT_DATE('%Y-%m', DATE(start_date)) AS month,
        start_station_id,
        start_station_name,
        COUNT(*) AS ride_count,
        ROUND(SUM(duration) / 60, 2) AS total_duration_minutes
    FROM `bigquery-public-data.london_bicycles.cycle_hire`
    WHERE start_date IS NOT NULL
      AND bike_id IS NOT NULL
      AND start_station_id IS NOT NULL
      AND end_station_id IS NOT NULL
      AND LOWER(TRIM(end_station_name)) != 'unreturned'
      AND duration IS NOT NULL
      AND duration >= 0
      AND DATE(start_date) >= DATE '2017-01-01'
      AND DATE(start_date) < DATE '2023-01-01'
    GROUP BY month, start_station_id, start_station_name
    ORDER BY month, total_duration_minutes DESC
    """
    return get_client().query(sql).to_dataframe()


@st.cache_data(ttl=3600)
def load_monthly_station_rentals():
    sql = """
    SELECT
        FORMAT_DATE('%Y-%m', DATE(start_date)) AS month,
        start_station_id,
        start_station_name,
        COUNT(*) AS rental_count
    FROM `bigquery-public-data.london_bicycles.cycle_hire`
    WHERE start_date IS NOT NULL
      AND bike_id IS NOT NULL
      AND start_station_id IS NOT NULL
      AND end_station_id IS NOT NULL
      AND LOWER(TRIM(end_station_name)) != 'unreturned'
      AND DATE(start_date) >= DATE '2017-01-01'
      AND DATE(start_date) < DATE '2023-01-01'
    GROUP BY month, start_station_id, start_station_name
    ORDER BY month, start_station_name
    """
    return get_client().query(sql).to_dataframe()


def _top_monthly_stations(df, count_column):
    df = df.copy()
    df["station"] = (
        df["start_station_name"].fillna("Unknown")
        + " ("
        + df["start_station_id"].astype("Int64").astype(str)
        + ")"
    )
    top_stations = (
        df.groupby("station")[count_column]
        .sum()
        .nlargest(20)
        .index
        .tolist()
    )
    return df[df["station"].isin(top_stations)]


def render_monthly_usage():
    st.title("Monthly usage")
    st.caption("Monthly station usage based on the London cycle hire data, 2017–2022")

    usage_tabs = st.tabs([
        "Rental count - top 20 stations",
        "Rental duration - top 20 stations",
    ])

    with usage_tabs[0]:
        rentals = load_monthly_station_rentals()
        if rentals.empty:
            st.info("No monthly rental data is available.")
        else:
            plot_data = _top_monthly_stations(rentals, "rental_count")
            station_totals = (
                plot_data.groupby(
                    ["start_station_id", "start_station_name", "station"],
                    as_index=False,
                )["rental_count"]
                .sum()
                .sort_values(
                    ["rental_count", "station"],
                    ascending=[False, True],
                )
            )
            station_order = station_totals["station"].tolist()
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
                .properties(height=650)
            )
            st.altair_chart(heatmap, width="stretch")

            monthly_totals = (
                rentals.groupby("month", as_index=False)["rental_count"]
                .sum()
                .sort_values("rental_count", ascending=False)
            )
            busiest_month = monthly_totals.iloc[0]
            show_key_finding(
                f"**Key finding:** {busiest_month['month']} had the highest "
                f"monthly rental total across stations "
                f"({int(busiest_month['rental_count']):,} rentals)."
            )
            ranked_stations = station_totals.rename(columns={
                "rental_count": "Total rentals",
                "start_station_id": "Station ID",
                "start_station_name": "Start station",
            })
            ranked_stations.insert(0, "Rank", range(1, len(ranked_stations) + 1))
            st.dataframe(
                ranked_stations[["Rank", "Start station", "Station ID", "Total rentals"]],
                hide_index=True,
                width="stretch",
            )

    with usage_tabs[1]:
        duration = load_monthly_station_duration()
        if duration.empty:
            st.info("No monthly duration data is available.")
        else:
            measure = "Total duration"
            value_column = "total_duration_minutes"
            plot_data = _top_monthly_stations(duration, "ride_count")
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
            station_order = station_totals["station"].tolist()
            heatmap = (
                alt.Chart(plot_data)
                .mark_rect()
                .encode(
                    x=alt.X("month:N", title="Month", sort="ascending"),
                    y=alt.Y("station:N", title="Start station", sort=station_order),
                    color=alt.Color(
                        f"{value_column}:Q",
                        title=measure + " (minutes)",
                        scale=alt.Scale(scheme="viridis"),
                    ),
                    tooltip=[
                        alt.Tooltip("station:N", title="Start station"),
                        alt.Tooltip("month:N", title="Month"),
                        alt.Tooltip(
                            f"{value_column}:Q",
                            title=measure + " (minutes)",
                            format=".2f",
                        ),
                        alt.Tooltip("ride_count:Q", title="Rentals", format=","),
                    ],
                )
                .properties(height=650)
            )
            st.altair_chart(heatmap, width="stretch")

            peak = (
                duration.groupby("month", as_index=False)[value_column]
                .sum()
                .sort_values(value_column, ascending=False)
                .iloc[0]
            )
            peak_value = f"{peak[value_column]:,.2f} minutes"
            finding = (
                f"**Key finding:** {peak['month']} had the highest combined "
                f"total duration across stations ({peak_value})."
            )
            show_key_finding(finding)
            ranked_stations = station_totals.rename(columns={
                "start_station_id": "Station ID",
                "start_station_name": "Start station",
                value_column: "Total duration (minutes)",
            })
            ranked_stations.insert(0, "Rank", range(1, len(ranked_stations) + 1))
            st.dataframe(
                ranked_stations[[
                    "Rank",
                    "Start station",
                    "Station ID",
                    "Total duration (minutes)",
                ]],
                hide_index=True,
                width="stretch",
            )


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


def render_summary():
    st.title("London bike hire summary")
    st.caption(
        "Summary of the dashboard views. Data: 2017–2022"
    )

    annual_summary = load_summary_annual()
    if annual_summary.empty:
        st.info("No hire data is available for 2017–2022.")
        return

    total_hires = int(annual_summary["total_hires"].sum())
    st.subheader("Overview")
    st.metric("Total hires", f"{total_hires:,}")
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
        .properties(height=320)
    )
    st.altair_chart(hires_chart, width="stretch")
    busiest_year = annual_summary.loc[annual_summary["total_hires"].idxmax()]
    show_key_finding(
        f"**Key finding:** {int(busiest_year['year'])} had the most hires, "
        f"with {int(busiest_year['total_hires']):,}."
    )

    st.subheader("Low rides")
    low_rides = load_bottom_40_stations()
    if low_rides.empty:
        st.info("No low-demand station data is available.")
    else:
        lowest_demand = low_rides.iloc[0]
        low_metric1, low_metric2, low_metric3 = st.columns(3)
        low_metric1.metric("Stations analyzed", f"{len(low_rides):,}")
        low_metric2.metric(
            "Lowest active-day average",
            f"{lowest_demand['avg_rides_per_active_day']:.1f} rides",
        )
        low_metric3.metric(
            "Lowest-demand station",
            str(lowest_demand["station_name"]),
        )

        low_rides_chart_data = low_rides.head(10).copy()
        low_rides_chart = (
            alt.Chart(low_rides_chart_data)
            .mark_bar(color="#E76F51")
            .encode(
                x=alt.X(
                    "avg_rides_per_active_day:Q",
                    title="Average rides per active day",
                ),
                y=alt.Y(
                    "station_name:N",
                    sort=low_rides_chart_data["station_name"].tolist(),
                    title=None,
                ),
                tooltip=[
                    alt.Tooltip("station_name:N", title="Station"),
                    alt.Tooltip(
                        "avg_rides_per_active_day:Q",
                        title="Avg rides per active day",
                        format=".1f",
                    ),
                    alt.Tooltip(
                        "share_days_with_rides:Q",
                        title="Days with rides (%)",
                        format=".1%",
                    ),
                ],
            )
            .properties(height=330)
        )
        st.altair_chart(low_rides_chart, width="stretch")
        show_key_finding(
            f"**Key finding:** {lowest_demand['station_name']} has the lowest "
            f"active-day demand ({lowest_demand['avg_rides_per_active_day']:.1f} "
            "rides); the chart shows the bottom10 lowest-demand stations."
        )

    st.subheader("Rebalancing")
    morning_ranking = load_morning_rebalancing()
    evening_ranking = load_evening_rebalancing()
    morning_column, evening_column = st.columns(2)

    with morning_column:
        st.markdown("**Weekday morning net outflow**")
        if morning_ranking.empty:
            st.info("No positive morning net-outflow stations were found.")
        else:
            morning_top = morning_ranking.head(5).copy()
            morning_chart = (
                alt.Chart(morning_top)
                .mark_bar(color="#2563EB")
                .encode(
                    x=alt.X(
                        "avg_net_departures:Q",
                        title="Avg net departures per morning",
                    ),
                    y=alt.Y(
                        "station:N",
                        sort=morning_top["station"].tolist(),
                        title=None,
                    ),
                    tooltip=[
                        alt.Tooltip("station:N", title="Station"),
                        alt.Tooltip(
                            "avg_net_departures:Q",
                            title="Avg net departures",
                            format=".1f",
                        ),
                        alt.Tooltip(
                            "pct_mornings_with_net_outflow:Q",
                            title="Mornings with net outflow (%)",
                            format=".1f",
                        ),
                    ],
                )
                .properties(height=250)
            )
            st.altair_chart(morning_chart, width="stretch")
            top_morning = morning_top.iloc[0]
            show_key_finding(
                f"**Key finding:** {top_morning['station']} leads with "
                f"{top_morning['avg_net_departures']:.1f} average net "
                "departures per weekday morning."
            )

    with evening_column:
        st.markdown("**Weekday evening net inflow**")
        if evening_ranking.empty:
            st.info("No positive evening net-inflow stations were found.")
        else:
            evening_top = evening_ranking.head(5).copy()
            evening_chart = (
                alt.Chart(evening_top)
                .mark_bar(color="#059669")
                .encode(
                    x=alt.X(
                        "avg_net_arrivals:Q",
                        title="Avg net arrivals per evening",
                    ),
                    y=alt.Y(
                        "station:N",
                        sort=evening_top["station"].tolist(),
                        title=None,
                    ),
                    tooltip=[
                        alt.Tooltip("station:N", title="Station"),
                        alt.Tooltip(
                            "avg_net_arrivals:Q",
                            title="Avg net arrivals",
                            format=".1f",
                        ),
                        alt.Tooltip(
                            "pct_evenings_with_net_inflow:Q",
                            title="Evenings with net inflow (%)",
                            format=".1f",
                        ),
                    ],
                )
                .properties(height=250)
            )
            st.altair_chart(evening_chart, width="stretch")
            top_evening = evening_top.iloc[0]
            show_key_finding(
                f"**Key finding:** {top_evening['station']} leads with "
                f"{top_evening['avg_net_arrivals']:.1f} average net arrivals "
                "per weekday evening."
            )

    st.subheader("Missing bikes")
    missing_ids = int(annual_summary["missing_bike_id_hires"].sum())
    unreturned_hires = int(annual_summary["unreturned_hires"].sum())
    missing_id_unreturned = int(
        annual_summary["missing_id_unreturned_hires"].sum()
    )
    missing_metric1, missing_metric2, missing_metric3 = st.columns(3)
    missing_metric1.metric("Unreturned hires", f"{unreturned_hires:,}")
    missing_metric2.metric("Missing bike IDs", f"{missing_ids:,}")
    missing_metric3.metric(
        "Missing bike ID share",
        f"{100 * missing_ids / total_hires:.6f}%",
    )

    unreturned_chart = (
        alt.Chart(annual_summary)
        .mark_bar(color="#E76F51")
        .encode(
            x=alt.X("year:O", title="Start year"),
            y=alt.Y("unreturned_hires:Q", title="Unreturned hires"),
            tooltip=[
                alt.Tooltip("year:O", title="Year"),
                alt.Tooltip(
                    "unreturned_hires:Q",
                    title="Unreturned hires",
                    format=",",
                ),
                alt.Tooltip(
                    "missing_bike_id_hires:Q",
                    title="Missing bike IDs",
                    format=",",
                ),
            ],
        )
        .properties(height=320)
    )
    st.altair_chart(unreturned_chart, width="stretch")
    peak_unreturned_year = annual_summary.loc[
        annual_summary["unreturned_hires"].idxmax()
    ]
    missing_id_finding = (
        f"All {missing_ids:,} hires with missing bike IDs also have an "
        "Unreturned end station."
        if missing_ids == missing_id_unreturned
        else f"{missing_id_unreturned:,} of {missing_ids:,} hires with missing "
        "bike IDs have an Unreturned end station."
    )
    show_key_finding(
        f"**Key finding:** Unreturned hires peaked in "
        f"{int(peak_unreturned_year['year'])} "
        f"({int(peak_unreturned_year['unreturned_hires']):,}). "
        f"{missing_id_finding}"
    )

    st.dataframe(
        annual_summary.rename(columns={
            "year": "Year",
            "total_hires": "Total hires",
            "missing_bike_id_hires": "Missing bike IDs",
            "unreturned_hires": "Unreturned hires",
            "missing_id_unreturned_hires": "Missing IDs marked Unreturned",
        }),
        width="stretch",
        hide_index=True,
    )

    st.subheader("Business Value from analysis")
    st.markdown(
        """
        - **:alarm_clock: Saves time:**

          Station-level demand and hourly flow summaries help operations teams
          prioritize **where and when** to review capacity or schedule bike
          rebalancing, instead of relying on manual trip-by-trip analysis.

        - **:money_with_wings: Controls costs and supports revenue:**

          Identifying underused capacity and recurring supply-demand imbalances
          can **guide dock allocation** and **bike positioning**, helping avoid
          unnecessary capacity expansion while improving bike availability where
          demand is stronger.

        - **:briefcase: Supports company goals:**

          The demand, rebalancing, and data-quality views provide evidence for
          **more reliable service**, **better operational decisions**, and a
          **smoother customer experience**.

        - **:bike: Missing data insights:**

          The missing-bike and unreturned-bike analyses help identify
          **data-quality issues** and **operational risks**, supporting better
          **bike tracking** and **customer service**.
        """
    )


def render_overview():
    st.title("Overview")
    st.sidebar.header("Filters")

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

    selected_year = st.sidebar.selectbox(
        "Year",
        options=year_options,
        index=len(year_options) - 2,
        key="year_selector",
    )

    top_n = st.sidebar.slider("Max routes shown", 10, 500, 150)

    active_station_count = st.sidebar.slider(
        "Most active stations shown", 1, 50, 20
    )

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
        [20, 150, 90, 220] if index in active_station_indexes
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
        .join(
            station_coordinates.add_prefix("station_"),
            on="start_station_name",
        )
        .dropna(subset=["station_latitude", "station_longitude"])
        .join(
            stations.set_index("station_name")[["station_radius"]],
            on="start_station_name",
        )
    )

    same_station_journeys["loop_radius"] = (
        same_station_journeys["station_radius"] + 8
    )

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

    average_duration_s = year_kpis["average_duration_s"]
    average_duration_label = "n/a"
    if average_duration_s is not None and math.isfinite(float(average_duration_s)):
        average_duration_label = f"{float(average_duration_s) / 60:.1f} min"

    median_duration_s = year_kpis["median_duration_s"]
    median_duration_label = "n/a"
    if median_duration_s is not None and math.isfinite(float(median_duration_s)):
        median_duration_label = f"{float(median_duration_s) / 60:.1f} min"

    minimum_duration_s = year_kpis["minimum_duration_s"]
    minimum_duration_label = "n/a"
    if minimum_duration_s is not None and math.isfinite(float(minimum_duration_s)):
        minimum_duration_label = f"{float(minimum_duration_s) / 60:.1f} min"

    maximum_duration_s = year_kpis["maximum_duration_s"]
    maximum_duration_label = "n/a"
    if maximum_duration_s is not None and math.isfinite(float(maximum_duration_s)):
        maximum_duration_label = f"{float(maximum_duration_s) / 60:.1f} min"

    st.markdown(
        """
        <style>
        .st-key-overview-kpis [data-testid="stMetric"] {
            align-items: center;
            text-align: center;
        }
        .st-key-overview-kpis [data-testid="stMetricLabel"],
        .st-key-overview-kpis [data-testid="stMetricValue"] {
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
        .st-key-overview-kpis [data-testid="stMetricDelta"] {
            display: flex;
            justify-content: center;
            text-align: center;
            width: 100%;
        }
        .st-key-most-active-station-kpi [data-testid="stMetricValue"],
        .st-key-most-active-station-kpi [data-testid="stMetricValue"] *,
        .st-key-least-active-station-kpi [data-testid="stMetricValue"],
        .st-key-least-active-station-kpi [data-testid="stMetricValue"] * {
            font-size: clamp(0.75rem, 1vw, 0.95rem) !important;
            line-height: 1.2;
            overflow-wrap: anywhere;
            text-align: center;
            white-space: normal;
            word-break: break-word;
        }
        .st-key-most-active-station-kpi [data-testid="stCaptionContainer"],
        .st-key-least-active-station-kpi [data-testid="stCaptionContainer"] {
            text-align: center;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
    with st.container(key="overview-kpis"):
        first_row = st.columns([1, 2, 2, 1])
        first_row[1].metric(
            "Total journeys",
            f"{int(year_kpis['total_journeys']):,}",
        )
        first_row[2].metric("Duration monitored", "2017–2022")

        second_row = st.columns(3)
        second_row[0].metric("Average journey duration", average_duration_label)
        second_row[1].metric("Median journey duration", median_duration_label)
        with second_row[2].container(key="most-active-station-kpi"):
            second_row[2].metric("Most active station", str(most_active_station))
            if max_station_activity > 0:
                second_row[2].caption(
                    f"{int(most_active_station_departures):,} departures + "
                    f"{int(most_active_station_arrivals):,} arrivals"
                )

        third_row = st.columns(3)
        third_row[0].metric("Min journey duration", minimum_duration_label)
        third_row[1].metric("Max journey duration", maximum_duration_label)
        with third_row[2].container(key="least-active-station-kpi"):
            third_row[2].metric(
                "Least active station (with trips)",
                str(least_active_station),
            )
            if max_station_activity > 0:
                third_row[2].caption(
                    f"{int(least_active_station_activity):,} arrivals + departures"
                )

    arc_layer = pdk.Layer(
        "ArcLayer", arcs,
        get_source_position=["start_longitude", "start_latitude"],
        get_target_position=["end_longitude", "end_latitude"],
        get_width="arc_width",
        get_height="arc_height",
        get_source_color=[255, 255, 255, 20],
        get_target_color="arc_color",
        pickable=True,
    )

    station_layer = pdk.Layer(
        "ScatterplotLayer", stations,
        get_position=["longitude", "latitude"],
        get_radius="station_radius", get_fill_color="station_color",
        pickable=True,
    )

    same_station_layer = pdk.Layer(
        "ScatterplotLayer", same_station_journeys,
        get_position=["station_longitude", "station_latitude"],
        get_radius="loop_radius",
        get_line_color=[10, 50, 221, 220],
        get_line_width="loop_width",
        line_width_units="pixels",
        line_width_max_pixels=8,
        filled=False,
        stroked=True,
        pickable=True,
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
            f"departures and {int(most_active_station_arrivals):,} arrivals."
            f" **{least_active_station}** is the least station in "
            f"{selected_year}, with {int(least_active_station_departures):,} "
            f"departures and {int(least_active_station_arrivals):,} arrivals."
        )

    st.subheader("Top routes")

    visible_route_indexes = arcs.index.union(same_station_journeys.index)

    route_table = routes.loc[visible_route_indexes, [
        "start_station_name", "end_station_name", "journeys", "avg_duration_s"
    ]].sort_values("journeys", ascending=False).copy()

    route_table["avg_duration_min"] = route_table.pop("avg_duration_s") / 60

    route_table.insert(0, "Rank", range(1, len(route_table) + 1))

    st.dataframe(route_table, width="stretch", hide_index=True)


def render_low_rides():
    st.title("Low rides")
    st.subheader("Low-demand station capacity")

    st.caption(
        "Bottom 40 stations ranked by active-day ride demand from 2017–2022."
    )

    try:
        low_rides_summary = load_bottom_40_stations()
    except Exception as exc:
        st.error(f"Could not load the low-demand station analysis: {exc}")
        low_rides_summary = None

    if low_rides_summary is not None and not low_rides_summary.empty:
        bottom_station_names = low_rides_summary["station_name"].tolist()
        low_rides_tabs = st.tabs([
            "Capacity quadrant",
            "Flow and stress",
            "Hourly net flow",
            "Raw data",
        ], on_change="rerun")

        if low_rides_tabs[0].open:
            with low_rides_tabs[0]:
                st.subheader("Capacity quadrant")
                low_rides_periods = load_low_rides_period_profiles(
                    tuple(bottom_station_names)
                )
                if low_rides_periods is not None and not low_rides_periods.empty:
                    utilization = low_rides_periods[
                        low_rides_periods["period"] == "All Days"
                    ].copy()
                    utilization = utilization[
                        utilization["docks_count"].fillna(0) > 0
                    ].copy()

                    if not utilization.empty:
                        utilization["dep_util_pct"] = (
                            utilization["dep_max_hourly"] / utilization["docks_count"] * 100
                        )
                        utilization["arr_util_pct"] = (
                            utilization["arr_max_hourly"] / utilization["docks_count"] * 100
                        )

                        fig = go.Figure(
                            go.Scatter(
                                x=utilization["dep_util_pct"],
                                y=utilization["arr_util_pct"],
                                mode="markers",
                                marker={
                                    "size": utilization["docks_count"],
                                    "sizemode": "area",
                                    "sizeref": (
                                        2 * utilization["docks_count"].max() / (24 ** 2)
                                    ),
                                    "color": utilization["dep_util_pct"],
                                    "colorscale": "RdYlGn",
                                    "showscale": True,
                                    "colorbar": {"title": "Departure<br>utilization %"},
                                    "line": {"width": 1, "color": "black"},
                                },
                                text=utilization["station_name"],
                                hovertemplate=(
                                    "<b>%{text}</b><br>"
                                    "Departure utilization: %{x:.1f}%<br>"
                                    "Arrival utilization: %{y:.1f}%"
                                    "<extra></extra>"
                                ),
                            )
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
                            height=550,
                            xaxis_title="Peak departure utilization (% of docks)",
                            yaxis_title="Peak arrival utilization (% of docks)",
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
                        show_key_finding(
                            f"**Key finding:** {len(low_utilization)} of "
                            f"{len(utilization)} stations stay below 50% of dock "
                            "capacity at peak for both arrivals and departures. "
                            f"{peak_load['station_name']} has the highest peak "
                            f"utilization ({peak_load['peak_util_pct']:.1f}%)."
                            f" **Reviewing the capacity and flow data** for these stations can help identify **opportunities for optimization.**"
                        )
                    else:
                        st.info("No dock capacity data is available for the bottom 40 stations.")
                else:
                    st.info("No 2022 capacity profiles are available.")

        if low_rides_tabs[1].open:
            with low_rides_tabs[1]:
                st.subheader("Flow and stress")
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
                                    "size": flow["docks_count"].fillna(10) * 1.5,
                                    "color": "#5DADE2",
                                    "line": {"width": 1, "color": "black"},
                                },
                                text=flow["station_name"],
                                hovertemplate="<b>%{text}</b><br>Departures: %{x:.1f}<br>Arrivals: %{y:.1f}<extra></extra>",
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
                                    "size": flow["docks_count"].fillna(10) * 1.5,
                                    "color": "#E74C3C",
                                    "line": {"width": 1, "color": "black"},
                                },
                                text=flow["station_name"],
                                hovertemplate="<b>%{text}</b><br>Departures: %{x}<br>Arrivals: %{y}<extra></extra>",
                            ),
                            row=1,
                            col=2,
                        )
                        fig.update_layout(height=500, showlegend=False)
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
                st.subheader("Hourly net flow")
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
                st.subheader("Raw data")
                st.dataframe(
                    low_rides_summary,
                    width="stretch",
                    hide_index=True,
                )
    else:
        st.info("No low-demand station data is available.")


def render_rebalancing():
    st.title("Rebalancing")
    morning_tab, evening_tab = st.tabs([
        "Morning rebalancing",
        "Evening rebalancing",
    ], on_change="rerun")

    if morning_tab.open:
        with morning_tab:
            st.subheader("Morning bike rebalancing")

            st.caption(
                "2021–2022 trip data. Weekdays, 7~10 am London time.¹ "
                "The ranking includes stations whose cleaned names match the station "
                "lookup (dim_stations) and where more bikes left than arrived on average. "
                "Stations are ranked by average net departures."
            )

            morning_ranking = load_morning_rebalancing()

            if morning_ranking.empty:
                st.info("No stations in the lookup had a positive average morning net outflow.")
            else:
                top_10 = morning_ranking.head(10).copy()
                top_10["station_label"] = top_10["station"]

                st.markdown("**Top 10 stations by average net departures**")
                morning_chart = (
                    alt.Chart(top_10)
                    .mark_bar(color="#2563EB")
                    .encode(
                        x=alt.X(
                            "avg_net_departures:Q",
                            title="Average net departures (bikes per weekday morning)",
                        ),
                        y=alt.Y(
                            "station_label:N",
                            sort=top_10["station_label"].tolist(),
                            title=None,
                        ),
                        tooltip=[
                            alt.Tooltip("station:N", title="Station"),
                            alt.Tooltip(
                                "avg_net_departures:Q",
                                title="Average net departures",
                                format=".1f",
                            ),
                            alt.Tooltip(
                                "pct_mornings_with_net_outflow:Q",
                                title="Mornings with net outflow (%)",
                                format=".1f",
                            ),
                        ],
                    )
                    .properties(height=330)
                )
                st.altair_chart(morning_chart, width="stretch")
                top_station = top_10.iloc[0]
                show_key_finding(
                    f"**Key finding:** {top_station['station']} has the largest average "
                    f"weekday-morning net outflow ({top_station['avg_net_departures']:.1f} "
                    f"bikes), with net outflow on "
                    f"{top_station['pct_mornings_with_net_outflow']:.1f}% of mornings."
                )

                st.markdown("**Top 20 station details**")
                ranking_table = morning_ranking.drop(columns="station_key").round({
                    "avg_net_departures": 1,
                    "pct_mornings_with_net_outflow": 1,
                    "net_outflow_pct_of_capacity": 1,
                }).rename(columns={
                    "station": "Station",
                    "avg_net_departures": "Avg net departures",
                    "pct_mornings_with_net_outflow": "Mornings with net outflow (%)",
                    "dock_count": "Recorded docks",
                    "net_outflow_pct_of_capacity": "Net outflow (% of dock capacity)",
                })
                st.dataframe(ranking_table, width="stretch", hide_index=True)
                st.caption(
                    "¹ We chose 7~10 am to capture weekday travel before and around "
                    "the start of the workday."
                )

                st.subheader("Hourly flows by station")
                station_names = morning_ranking.set_index("station_key")["station"].to_dict()
                selected_station = st.selectbox(
                    "Select a station from the morning ranking",
                    options=list(station_names),
                    format_func=station_names.__getitem__,
                )
                hourly_flows = load_morning_hourly_flows(selected_station)

                if hourly_flows.empty:
                    st.info("No weekday morning data is available for this station.")
                else:
                    hour_labels = {7: "7–8 am", 8: "8–9 am", 9: "9–10 am"}
                    hourly_flows["hour_label"] = hourly_flows["london_hour"].map(hour_labels)

                    chart_data = hourly_flows.rename(columns={
                        "avg_departures": "Departures",
                        "avg_arrivals": "Arrivals",
                    }).melt(
                        id_vars="hour_label",
                        value_vars=["Departures", "Arrivals"],
                        var_name="movement",
                        value_name="avg_bikes",
                    )

                    hourly_chart = (
                        alt.Chart(chart_data)
                        .mark_bar()
                        .encode(
                            x=alt.X(
                                "hour_label:N", title="London time",
                                sort=list(hour_labels.values()),
                            ),
                            xOffset=alt.XOffset(
                                "movement:N", sort=["Departures", "Arrivals"]
                            ),
                            y=alt.Y("avg_bikes:Q", title="Average bikes per weekday"),
                            color=alt.Color(
                                "movement:N",
                                title=None,
                                scale=alt.Scale(
                                    domain=["Departures", "Arrivals"],
                                    range=["#2563EB", "#059669"],
                                ),
                            ),
                            tooltip=[
                                alt.Tooltip("hour_label:N", title="London time"),
                                alt.Tooltip("movement:N", title="Movement"),
                                alt.Tooltip("avg_bikes:Q", title="Average bikes", format=".1f"),
                            ],
                        )
                        .properties(height=300)
                    )
                    st.altair_chart(hourly_chart, width="stretch")
                    busiest_hour = chart_data.sort_values("avg_bikes").iloc[-1]
                    show_key_finding(
                        f"**Key finding:** {busiest_hour['movement']} peak at "
                        f"{busiest_hour['hour_label']} for "
                        f"{busiest_hour['avg_bikes']:.1f} bikes per weekday."
                    )

            if not morning_ranking.empty:
                st.subheader("Morning net outflow by year")
                st.caption(
                    f"{station_names[selected_station]} · "
                    "Weekdays, 7 am to before 10 am London time. "
                    "Included mornings with no recorded movements count as zero."
                )

                daily_flows = load_daily_morning_flows(selected_station)

                if daily_flows.empty:
                    st.info("No weekday mornings were available for this station.")
                else:
                    available_years = sorted(daily_flows["year"].astype(str).unique())

                    selected_year = st.radio(
                        "Year",
                        options=["Both years", *available_years],
                        horizontal=True,
                        key="morning_outflow_year",
                    )

                    if selected_year != "Both years":
                        daily_flows = daily_flows.loc[
                            daily_flows["year"] == int(selected_year)
                        ].copy()
                    daily_flows["had_net_outflow"] = daily_flows["net_departures"] > 0

                    yearly_summary = daily_flows.groupby("year", as_index=False).agg(
                        mornings_included=("london_date", "size"),
                        avg_net_departures=("net_departures", "mean"),
                        share_with_net_outflow=("had_net_outflow", "mean"),
                    )
                    yearly_summary["pct_with_net_outflow"] = (
                        yearly_summary.pop("share_with_net_outflow") * 100
                    )

                    st.dataframe(
                        yearly_summary.round({
                            "avg_net_departures": 1,
                            "pct_with_net_outflow": 1,
                        }).rename(columns={
                            "year": "Year",
                            "mornings_included": "Mornings included",
                            "avg_net_departures": "Avg net departures",
                            "pct_with_net_outflow": "Mornings with net outflow (%)",
                        }),
                        width="stretch",
                        hide_index=True,
                    )

                    st.markdown("**Distribution of daily morning net outflow**")

                    histogram_data = daily_flows.copy()
                    mornings_per_year = histogram_data.groupby("year")[
                        "net_departures"
                    ].transform("size")
                    histogram_data["morning_pct"] = 100 / mornings_per_year

                    min_outflow = int(histogram_data["net_departures"].min())
                    max_outflow = int(histogram_data["net_departures"].max())
                    bin_extent = [min_outflow, max(max_outflow, min_outflow + 1)]

                    bars = (
                        alt.Chart()
                        .mark_bar(color="#2563EB")
                        .encode(
                            x=alt.X(
                                "net_departures:Q",
                                bin=alt.Bin(maxbins=30, extent=bin_extent),
                                title="Net departures per morning (bikes)",
                            ),
                            y=alt.Y(
                                "sum(morning_pct):Q",
                                title="Share of mornings",
                                axis=alt.Axis(labelExpr="datum.label + '%'"),
                            ),
                            tooltip=[
                                alt.Tooltip("year:N", title="Year"),
                                alt.Tooltip(
                                    "net_departures:Q",
                                    bin=alt.Bin(maxbins=30, extent=bin_extent),
                                    title="Net departures per morning (bikes)",
                                ),
                                alt.Tooltip("count():Q", title="Number of mornings", format="d"),
                                alt.Tooltip(
                                    "sum(morning_pct):Q",
                                    title="Share of mornings (%)",
                                    format=".1f",
                                ),
                            ],
                        )
                    )
                    layers = [bars]

                    dock_counts = morning_ranking.loc[
                        morning_ranking["station_key"] == selected_station, "dock_count"
                    ].dropna()

                    if not dock_counts.empty and dock_counts.iloc[0] > 0:
                        dock_count = float(dock_counts.iloc[0])
                        histogram_data["recorded_docks"] = dock_count

                        dock_line = (
                            alt.Chart()
                            .mark_rule(color="#475569", strokeDash=[5, 4])
                            .encode(x="max(recorded_docks):Q")
                        )
                        layers.append(dock_line)

                    histogram = (
                        alt.layer(*layers, data=histogram_data)
                        .properties(height=180)
                        .facet(row=alt.Row("year:O", sort="ascending", title=None))
                        .resolve_scale(x="shared", y="shared")
                    )

                    st.altair_chart(histogram, width="stretch")
                    positive_share = 100 * (
                        daily_flows["net_departures"] > 0
                    ).mean()
                    show_key_finding(
                        f"**Key finding:** Across the selected mornings, average net "
                        f"departures were {daily_flows['net_departures'].mean():.1f} "
                        f"bikes; {positive_share:.1f}% of weekdays had net outflow."
                    )

                    if len(layers) > 1:
                        st.caption(
                            f"Dashed line shows recorded dock capacity ({dock_count:g} docks)."
                        )

    if evening_tab.open:
        with evening_tab:
            st.subheader("Evening bike rebalancing")

            st.caption(
                "2021–2022 trip data. Monday to Friday, 5 pm to before 8 pm London time.² "
                "The ranking includes only stations "
                "whose cleaned names match the station lookup (dim_stations) and where, "
                "on average, more bikes arrived than left. Stations are ranked by average net arrivals. "
            )

            evening_ranking = load_evening_rebalancing()

            if evening_ranking.empty:
                st.info("No stations in the lookup had a positive average evening net inflow.")
            else:
                evening_top_10 = evening_ranking.head(10).copy()
                evening_top_10["station_label"] = evening_top_10["station"]

                evening_chart = (
                    alt.Chart(evening_top_10)
                    .mark_bar(color="#059669")
                    .encode(
                        x=alt.X(
                            "avg_net_arrivals:Q",
                            title="Average net arrivals (bikes per weekday evening)",
                        ),
                        y=alt.Y(
                            "station_label:N",
                            sort=evening_top_10["station_label"].tolist(),
                            title=None,
                        ),
                        tooltip=[
                            alt.Tooltip("station:N", title="Station"),
                            alt.Tooltip(
                                "avg_net_arrivals:Q",
                                title="Average net arrivals",
                                format=".1f",
                            ),
                            alt.Tooltip(
                                "pct_evenings_with_net_inflow:Q",
                                title="Evenings with net inflow (%)",
                                format=".1f",
                            ),
                        ],
                    )
                    .properties(title="Top 10 stations by average net arrivals", height=330)
                )
                st.altair_chart(evening_chart, width="stretch")
                top_evening_station = evening_top_10.iloc[0]
                show_key_finding(
                    f"**Key finding:** {top_evening_station['station']} has the largest "
                    f"average weekday-evening net inflow "
                    f"({top_evening_station['avg_net_arrivals']:.1f} bikes), with net "
                    f"inflow on {top_evening_station['pct_evenings_with_net_inflow']:.1f}% "
                    "of evenings."
                )

                st.markdown("**Top 20 station details**")
                evening_table = evening_ranking.drop(columns="station_key").round({
                    "avg_net_arrivals": 1,
                    "pct_evenings_with_net_inflow": 1,
                }).rename(columns={
                    "station": "Station",
                    "avg_net_arrivals": "Avg net arrivals",
                    "pct_evenings_with_net_inflow": "Evenings with net inflow (%)",
                    "dock_count": "Recorded docks",
                    "weekday_evenings": "Weekday evenings analysed",
                })
                st.dataframe(evening_table, width="stretch", hide_index=True)
                st.caption(
                    "² We chose 5–8 pm to capture weekday travel before and around the end of the workday. "
                )

            if not evening_ranking.empty:
                st.subheader("Evening flows by station")
                st.caption("Monday to Friday, 5 pm to before 8 pm London time.")

                evening_station_names = (
                    evening_ranking.set_index("station_key")["station"].to_dict()
                )
                selected_evening_station = st.selectbox(
                    "Select a station from the evening ranking",
                    options=list(evening_station_names),
                    format_func=evening_station_names.__getitem__,
                    key="evening_station",
                )
                evening_hourly = load_evening_hourly_flows(selected_evening_station)

                if evening_hourly.empty:
                    st.info("No weekday evening data is available for this station.")
                else:
                    # Hourly arrivals and departures
                    available_years = sorted(evening_hourly["year"].astype(int).unique())
                    chart_year = st.radio(
                        "Year for hourly chart",
                        options=["All available years", *available_years],
                        horizontal=True,
                        key="evening_hourly_year",
                    )
                    chart_rows = evening_hourly
                    if chart_year != "All available years":
                        chart_rows = evening_hourly.loc[evening_hourly["year"] == chart_year]

                    hour_labels = {17: "5–6 pm", 18: "6–7 pm", 19: "7–8 pm"}
                    hourly_average = chart_rows.groupby("london_hour", as_index=False).agg(
                        Arrivals=("arrivals", "mean"),
                        Departures=("departures", "mean"),
                    )
                    hourly_average["hour_label"] = hourly_average["london_hour"].map(hour_labels)
                    hourly_chart_data = hourly_average.melt(
                        id_vars="hour_label",
                        value_vars=["Arrivals", "Departures"],
                        var_name="movement",
                        value_name="avg_bikes",
                    )

                    evening_hourly_chart = (
                        alt.Chart(hourly_chart_data)
                        .mark_bar()
                        .encode(
                            x=alt.X("hour_label:N", sort=list(hour_labels.values()), title="London time"),
                            xOffset=alt.XOffset("movement:N", sort=["Arrivals", "Departures"]),
                            y=alt.Y("avg_bikes:Q", title="Average bikes per weekday"),
                            color=alt.Color(
                                "movement:N",
                                title=None,
                                scale=alt.Scale(
                                    domain=["Arrivals", "Departures"],
                                    range=["#059669", "#2563EB"],
                                ),
                            ),
                            tooltip=[
                                alt.Tooltip("hour_label:N", title="Hour"),
                                alt.Tooltip("movement:N", title="Movement"),
                                alt.Tooltip("avg_bikes:Q", title="Average bikes", format=".1f"),
                            ],
                        )
                        .properties(height=300)
                    )
                    st.altair_chart(evening_hourly_chart, width="stretch")
                    busiest_evening_hour = hourly_chart_data.sort_values(
                        "avg_bikes"
                    ).iloc[-1]
                    show_key_finding(
                        f"**Key finding:** {busiest_evening_hour['movement']} peak at "
                        f"{busiest_evening_hour['hour_label']} for "
                        f"{busiest_evening_hour['avg_bikes']:.1f} bikes per weekday."
                    )

                    # Yearly summary from daily evening totals
                    daily_evening = evening_hourly.groupby(
                        ["year", "london_date"], as_index=False
                    ).agg(
                        arrivals=("arrivals", "sum"),
                        departures=("departures", "sum"),
                    )
                    daily_evening["net_inflow"] = daily_evening["arrivals"] - daily_evening["departures"]
                    daily_evening["had_net_inflow"] = daily_evening["net_inflow"] > 0

                    yearly_evening = daily_evening.groupby("year", as_index=False).agg(
                        evenings_included=("london_date", "size"),
                        avg_net_inflow=("net_inflow", "mean"),
                        share_with_net_inflow=("had_net_inflow", "mean"),
                    )
                    yearly_evening["pct_with_net_inflow"] = (
                        100 * yearly_evening.pop("share_with_net_inflow")
                    )

                    st.markdown("**Evening net inflow by year**")
                    st.dataframe(
                        yearly_evening.round({
                            "avg_net_inflow": 1,
                            "pct_with_net_inflow": 1,
                        }).rename(columns={
                            "year": "Year",
                            "evenings_included": "Weekday evenings included",
                            "avg_net_inflow": "Avg net arrivals",
                            "pct_with_net_inflow": "Evenings with net inflow (%)",
                        }),
                        width="stretch",
                        hide_index=True,
                    )

                    # Yearly histograms with shared bins and a dock-count reference
                    st.markdown("**Distribution of daily evening net inflow**")

                    evening_hist_data = daily_evening.copy()
                    evenings_per_year = evening_hist_data.groupby("year")[
                        "net_inflow"
                    ].transform("size")
                    evening_hist_data["evening_pct"] = 100 / evenings_per_year

                    min_inflow = int(evening_hist_data["net_inflow"].min())
                    max_inflow = int(evening_hist_data["net_inflow"].max())
                    inflow_bins = alt.Bin(
                        maxbins=30,
                        extent=[min_inflow, max(max_inflow, min_inflow + 1)],
                    )
                    x_title = "Net arrivals per weekday evening (bikes)"

                    evening_bars = (
                        alt.Chart()
                        .mark_bar(color="#059669")
                        .encode(
                            x=alt.X("net_inflow:Q", bin=inflow_bins, title=x_title),
                            y=alt.Y(
                                "sum(evening_pct):Q",
                                title="Share of evenings",
                                axis=alt.Axis(labelExpr="datum.label + '%'"),
                            ),
                            tooltip=[
                                alt.Tooltip("year:N", title="Year"),
                                alt.Tooltip(
                                    "net_inflow:Q", bin=inflow_bins, title="Net arrivals range (bikes)"
                                ),
                                alt.Tooltip("count():Q", title="Number of evenings", format="d"),
                                alt.Tooltip(
                                    "sum(evening_pct):Q", title="Share of evenings (%)", format=".1f"
                                ),
                            ],
                        )
                    )
                    evening_layers = [evening_bars]

                    evening_dock_counts = evening_ranking.loc[
                        evening_ranking["station_key"] == selected_evening_station,
                        "dock_count",
                    ].dropna()

                    if not evening_dock_counts.empty and evening_dock_counts.iloc[0] > 0:
                        evening_dock_count = float(evening_dock_counts.iloc[0])
                        evening_hist_data["recorded_docks"] = evening_dock_count
                        evening_dock_line = (
                            alt.Chart()
                            .mark_rule(color="#475569", strokeDash=[5, 4])
                            .encode(x=alt.X("max(recorded_docks):Q", title=x_title))
                        )
                        evening_layers.append(evening_dock_line)

                    evening_histogram = (
                        alt.layer(*evening_layers, data=evening_hist_data)
                        .properties(height=180)
                        .facet(row=alt.Row("year:O", sort="ascending", title=None))
                        .resolve_scale(x="shared", y="shared")
                    )
                    st.altair_chart(evening_histogram, width="stretch")
                    net_inflow_share = 100 * (daily_evening["net_inflow"] > 0).mean()
                    show_key_finding(
                        f"**Key finding:** Across the selected station's weekday evenings, "
                        f"average net arrivals were {daily_evening['net_inflow'].mean():.1f} "
                        f"bikes; {net_inflow_share:.1f}% of evenings had net inflow."
                    )

                    if len(evening_layers) > 1:
                        st.caption(
                            f"Dashed line shows recorded dock capacity "
                            f"({evening_dock_count:g} docks)."
                        )

def render_missing_bikes():
    st.title("Missing bikes")
    st.subheader("Missing bike investigation")

    missing_tabs = st.tabs([
        "Overview",
        "Yearly Analysis",
        "Monthly Analysis",
        "Bike IDs Deepdive",
        "Bike Station Correlation",
    ], on_change="rerun")

    if missing_tabs[0].open:
        with missing_tabs[0]:
            st.subheader("Missing bike IDs")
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
            st.subheader("Unreturned by year")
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
            st.subheader("2017 monthly pattern")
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
            st.subheader("Top bike stations")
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
    with st.sidebar.expander("Navigation", expanded=True):
        section = st.radio(
            "Dashboard section",
            options=[
                "Overview",
                "Low rides",
                "Rebalancing",
                "Missing bikes",
                "Monthly usage",
                "Summary",
            ],
            key="dashboard_section_list",
            label_visibility="collapsed",
        )

    try:
        if section == "Summary":
            render_summary()
        elif section == "Overview":
            render_overview()
        elif section == "Monthly usage":
            render_monthly_usage()
        elif section == "Low rides":
            render_low_rides()
        elif section == "Rebalancing":
            render_rebalancing()
        elif section == "Missing bikes":
            render_missing_bikes()
        else:
            render_summary()
    except NotFound as exc:
        st.error(
            f"The configured BigQuery dataset `{PROJECT}.{DATASET}` was not found "
            f"in location EU. This section requires dbt models to be deployed."
        )
        st.caption("Run dbt for the dbt_bikes project, or select Monthly usage, which uses the public London cycle-hire dataset.")
    except Forbidden as exc:
        st.error("BigQuery access was denied. Check Application Default Credentials and project permissions.")


main()
