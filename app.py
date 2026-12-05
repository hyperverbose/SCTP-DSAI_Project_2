from html import escape
import math
import os
from dotenv import load_dotenv
import pydeck as pdk
import streamlit as st
import altair as alt
from google.cloud import bigquery

load_dotenv()

PROJECT = os.getenv("GCP_PROJECT_ID")
DATASET = "dbt_bikes"

st.set_page_config(layout="wide", page_title="London bike hire")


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
        AVG(duration) AS average_duration_s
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


# ---- Sidebar filters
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
if max_station_activity > 0:
    most_active_station_row = stations.loc[station_activity.idxmax()]
    most_active_station = most_active_station_row["station_name"]
    most_active_station_departures = most_active_station_row["from_journeys"]
    most_active_station_arrivals = most_active_station_row["to_journeys"]
else:
    most_active_station = "n/a"
    max_station_activity = 0
    most_active_station_departures = 0
    most_active_station_arrivals = 0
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

# ---- Join coordinates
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

# ---- KPIs
c1, c2, c3, c4 = st.columns([1, 1, 1, 2])
c1.metric("Total journeys", f"{int(year_kpis['total_journeys']):,}")

average_duration_s = year_kpis["average_duration_s"]
average_duration_label = "n/a"
if average_duration_s is not None and math.isfinite(float(average_duration_s)):
    average_duration_label = f"{float(average_duration_s) / 60:.1f} min"
c2.metric("Average journey duration", average_duration_label)

median_duration_s = year_kpis["median_duration_s"]
median_duration_label = "n/a"
if median_duration_s is not None and math.isfinite(float(median_duration_s)):
    median_duration_label = f"{float(median_duration_s) / 60:.1f} min"
c3.metric("Median journey duration", median_duration_label)
c4.markdown("Most active station")
c4.markdown(
    f'<div style="font-size:1.3rem; font-weight:600; line-height:1.3; '
    f'overflow-wrap:anywhere;">{escape(most_active_station)}</div>',
    unsafe_allow_html=True,
)
if max_station_activity > 0:
    c4.caption(
        f"{int(most_active_station_departures):,} departures + "
        f"{int(most_active_station_arrivals):,} arrivals"
    )

# ---- Map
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
st.pydeck_chart(pdk.Deck(
    layers=[station_layer, arc_layer, same_station_layer],
    initial_view_state=pdk.ViewState(latitude=51.51, longitude=-0.12, zoom=11, pitch=35),
    map_style="light",
    tooltip={"text": "{tooltip_text}"},
))

# ---- Table
st.subheader("Top routes")
visible_route_indexes = arcs.index.union(same_station_journeys.index)
route_table = routes.loc[visible_route_indexes, [
    "start_station_name", "end_station_name", "journeys", "avg_duration_s"
]].sort_values("journeys", ascending=False).copy()
route_table["avg_duration_min"] = route_table.pop("avg_duration_s") / 60
route_table.insert(0, "Rank", range(1, len(route_table) + 1))
st.dataframe(route_table, use_container_width=True, hide_index=True)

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


st.subheader("Morning bike rebalancing")
st.caption(
    "2021–2022 trip data. Weekdays, 7 am to before 10 am London time.¹ "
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
    st.altair_chart(morning_chart, use_container_width=True)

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
    st.dataframe(ranking_table, hide_index=True)
    st.caption(
        "¹ We chose 7–10 am to capture weekday travel before and around "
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
        st.altair_chart(hourly_chart, use_container_width=True)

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

        if len(layers) > 1:
            st.caption(
                f"Dashed line shows recorded dock capacity ({dock_count:g} docks)."
            )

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
    st.altair_chart(evening_chart, use_container_width=True)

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
    st.dataframe(evening_table, hide_index=True)
    st.caption(
        "² We chose 5–8 pm to capture weekday travel before and around the end of the workday. "
    )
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

        if len(evening_layers) > 1:
            st.caption(
                f"Dashed line shows recorded dock capacity "
                f"({evening_dock_count:g} docks)."
            )