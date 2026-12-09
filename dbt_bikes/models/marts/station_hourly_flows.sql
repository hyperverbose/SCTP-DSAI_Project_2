
{{
    config(materialized='table')
}}

with trips as (
    select
        start_station_name,
        start_date,
        end_station_name,
        end_date
    from {{ ref('fact_hires') }}
),

station_events as (
    -- Bike departures
    select
        lower(trim(start_station_name)) as station_key,
        start_date as event_time,
        'departure' as movement
    from trips

    union all

    -- Bike arrivals
    select
        lower(trim(end_station_name)) as station_key,
        end_date as event_time,
        'arrival' as movement
    from trips
),

hourly_counts as (
    select
        station_key,
        timestamp_trunc(
            event_time,
            hour,
            'Europe/London'
        ) as hour_start,
        countif(movement = 'departure') as departures,
        countif(movement = 'arrival') as arrivals
    from station_events
    where station_key is not null
      and station_key not in (
          '',
          'closed station',
          'unreturned'
      )
      and event_time >= timestamp('2021-01-01', 'Europe/London')
      and event_time < timestamp('2023-01-01', 'Europe/London')
    group by station_key, hour_start
)

select
    h.station_key,
    d.name as station_name,
    d.latitude,
    d.longitude,
    d.bikes_count,
    d.docks_count,
    d.nbEmptyDocks,
    h.hour_start,
    date(h.hour_start, 'Europe/London') as london_date,
    extract(
        hour from h.hour_start at time zone 'Europe/London'
    ) as london_hour,
    h.departures,
    h.arrivals,
    h.departures - h.arrivals as net_outflow

from hourly_counts h
left join {{ ref('dim_stations') }} d
    on h.station_key = lower(trim(d.name))
