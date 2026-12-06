
  
    

    create or replace table `project-3abb2516-714a-48f9-8a7`.`dbt_bikes`.`station_hourly_flows`
      
    
    

    
    OPTIONS()
    as (
      

with trips as (
    select
        start_station_name,
        start_date,
        end_station_name,
        end_date
    from `project-3abb2516-714a-48f9-8a7`.`dbt_bikes`.`stg_hires`
),

station_events as (
    select
        lower(trim(start_station_name)) as station_key,
        start_date as event_time,
        'departure' as movement
    from trips

    union all

    select
        lower(trim(end_station_name)) as station_key,
        end_date as event_time,
        'arrival' as movement
    from trips
),

hourly_counts as (
    select
        station_key,
        timestamp_trunc(event_time, hour, 'Europe/London') as hour_start,
        countif(movement = 'departure') as departures,
        countif(movement = 'arrival') as arrivals
    from station_events
    where station_key is not null
      and station_key not in ('', 'closed station', 'unreturned')
      and event_time >= timestamp('2021-01-01', 'Europe/London')
      and event_time < timestamp('2023-01-01', 'Europe/London')
    group by station_key, hour_start
)

select
    station_key,
    hour_start,
    date(hour_start, 'Europe/London') as london_date,
    extract(hour from hour_start at time zone 'Europe/London') as london_hour,
    departures,
    arrivals,
    departures - arrivals as net_outflow
from hourly_counts
    );
  