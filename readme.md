# London Bikes Analysis and Dashboard

### Requirements 

1. Set up GCS Application Default Credentials
    ```
    gcloud auth application-default login
    ```  
       
2. A Google Cloud project with the BigQuery API enabled; input your project ID in .env and dbt_bikes/profile.yml.

3. Two environment files are provided:
    - env_dbt(bike) is for dbt modelling and notebooks
    - env_st(bike2) for running the dashboard (app.py)

### Repository Contents





# London Bikes Analysis and Dashboard

### Requirements 

1. Set up GCS Application Default Credentials
    ```
    gcloud auth application-default login
    ```  
       
2. A Google Cloud project with the BigQuery API enabled; input your project ID in .env and dbt_bikes/profile.yml.

3. Use the `bike` Conda environment for dbt and notebooks. For the dashboard on macOS, use the project `.venv` as shown below.

### Run the Streamlit Dashboard

From the project directory, create the dashboard environment once and install its dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install streamlit altair pydeck plotly google-cloud-bigquery pandas pyarrow db-dtypes
```

Whenever you open a new terminal, activate `.venv` from the project directory before running the app:

```bash
source .venv/bin/activate
gcloud auth application-default login
python -m streamlit run app.py
```

Open [http://localhost:8501](http://localhost:8501) in your browser.



### Repository Contents

