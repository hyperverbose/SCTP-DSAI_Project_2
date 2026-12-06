
    select
      count(*) as failures,
      count(*) != 0 as should_warn,
      count(*) != 0 as should_error
    from (
      
    
  
    
    



select id
from `project-e798464b-cd8b-491d-95d`.`dbt_bikes`.`dim_stations`
where id is null



  
  
      
    ) dbt_internal_test