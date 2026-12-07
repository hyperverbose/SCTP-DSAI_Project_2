

  create or replace view `project-3abb2516-714a-48f9-8a7`.`dbt_bikes`.`stg_hires`
  OPTIONS()
  as with
stations as (
    select
        regexp_replace(regexp_replace(trim(name), r'\s+', ' '), r'\s+,', ',') as name
    from
        `bigquery-public-data`.`london_bicycles`.`cycle_stations`
),
normalised_missing_fix as (
    select
        nullif(regexp_replace(regexp_replace(trim(raw_name), r'\s+', ' '), r'\s+,', ','), '') as raw_name,
        nullif(regexp_replace(regexp_replace(trim(correct_name), r'\s+', ' '), r'\s+,', ','), '') as correct_name
    from
        `project-3abb2516-714a-48f9-8a7`.`dbt_bikes`.`missing_fix`
),
missing_fix as (
    select
        raw_name,
        correct_name
    from
        normalised_missing_fix  
    where raw_name is not null
      and correct_name is not null
),
trimmed_hires as (
    select
        h.* replace (
            nullif(regexp_replace(regexp_replace(trim(h.start_station_name), r'\s+', ' '), r'\s+,', ','), '') as start_station_name,
            nullif(regexp_replace(regexp_replace(trim(h.end_station_name), r'\s+', ' '), r'\s+,', ','), '') as end_station_name
        )
    from
        `bigquery-public-data`.`london_bicycles`.`cycle_hire` as h
),
fixed_hires as (
    select
        h.* replace (
            case
                when h.start_station_name = 'Exhibition Road, South Kensington' and h.start_station_id = 432
                    then 'Exhibition Road Museums 1, South Kensington'
                when h.start_station_name = 'Exhibition Road, South Kensington' and h.start_station_id = 428
                    then 'Exhibition Road, Knightsbridge'
                else coalesce(start_fix.correct_name, h.start_station_name)
            end as start_station_name,
            case
                when h.end_station_name = 'Exhibition Road, South Kensington' and h.end_station_id = 432
                    then 'Exhibition Road Museums 1, South Kensington'
                when h.end_station_name = 'Exhibition Road, South Kensington' and h.end_station_id = 428
                    then 'Exhibition Road, Knightsbridge'
                else coalesce(end_fix.correct_name, h.end_station_name)
            end as end_station_name
        )
    from
        trimmed_hires as h
    left join missing_fix as start_fix
        on h.start_station_name = start_fix.raw_name
    left join missing_fix as end_fix
        on h.end_station_name = end_fix.raw_name
),
duration_median as (
    select percentile_cont(duration, 0.5) over () as median_duration
    from fixed_hires
    qualify row_number() over () = 1
)
select
    h.* replace (
        case
            when exists (
                select 1
                from stations as s
                where s.name = h.start_station_name
            ) then h.start_station_name
            else 'Closed Station'
        end as start_station_name,
        case
            when h.end_station_name is null then 'Unreturned'
            when exists (
                select 1
                from stations as s
                where s.name = h.end_station_name
            ) then h.end_station_name
            else 'Closed Station'
        end as end_station_name,
        case
            when h.duration <= 0 then m.median_duration       
            when h.duration > 28800 then 28800
            else h.duration
        end as duration
    )
from
    fixed_hires as h
cross join 
    duration_median as m;

