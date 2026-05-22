import os
from datetime import date, datetime
from dateutil.relativedelta import relativedelta
import pandas as pd
import plotly.express as px
import requests
import streamlit as st

API_BASE_URL = os.getenv('API_BASE_URL', 'http://localhost:8000')

st.set_page_config(page_title='Azure FinOps Agent', layout='wide')
st.title('FinOps Agent')
st.caption('Monthly Azure cost reporting, tag-based billing allocation, anomaly detection, and LLM optimisation recommendations.')

with st.sidebar:
    st.header('Report inputs')


def parse_list(value: str):
    if not value:
        return []
    normalised = value.replace('\n', ',')
    return [x.strip() for x in normalised.split(',') if x.strip()]


def recent_months(count: int = 24):
    base = date.today().replace(day=1)
    return [(base - relativedelta(months=i)).strftime('%Y-%m') for i in range(count)]


def month_label(month: str) -> str:
    dt = datetime.strptime(month, '%Y-%m')
    return dt.strftime('%b %Y')


def delta_label(delta: dict | None) -> str | None:
    if not delta:
        return None
    absolute = float(delta.get('absolute_change', 0.0) or 0.0)
    percent = delta.get('percent_change')
    sign = '+' if absolute > 0 else ''
    if percent is None:
        return f'{sign}{absolute:,.2f} vs previous month'
    return f'{sign}{absolute:,.2f} ({sign}{percent:,.2f}%) vs previous month'


@st.cache_data(ttl=300)
def fetch_subscriptions():
    response = requests.get(f'{API_BASE_URL}/api/reports/subscriptions', timeout=60)
    response.raise_for_status()
    return response.json()


@st.cache_data(ttl=300)
def fetch_ucp_resource_groups(subscription_ids: tuple[str, ...]):
    if not subscription_ids:
        return []
    params = [('subscription_ids', sid) for sid in subscription_ids]
    params.append(('contains', 'ucp'))
    response = requests.get(f'{API_BASE_URL}/api/reports/resource-groups', params=params, timeout=60)
    response.raise_for_status()
    return response.json()


with st.sidebar:
    env_subscription_ids = parse_list(os.getenv('DEFAULT_SUBSCRIPTION_IDS', ''))
    subscriptions = []
    subscription_name_map = {}
    try:
        subscriptions = fetch_subscriptions()
        subscription_name_map = {s['id']: s.get('name', s['id']) for s in subscriptions if isinstance(s, dict) and s.get('id')}
    except Exception as exc:
        st.warning(f'Could not load subscriptions from backend: {exc}')

    subscription_options = list(subscription_name_map.keys())
    for sid in env_subscription_ids:
        if sid not in subscription_options:
            subscription_options.append(sid)
            subscription_name_map[sid] = sid

    subscription_ids = st.multiselect(
        'Subscriptions',
        options=subscription_options,
        default=[sid for sid in env_subscription_ids if sid in subscription_options],
        format_func=lambda sid: f"{subscription_name_map.get(sid, sid)} ({sid})",
        help='Select one or more subscriptions',
    )

    today = date.today()
    default_end_date = today
    default_start_date = today - relativedelta(months=2)
    selected_range = st.date_input(
        'Date range',
        value=(default_start_date, default_end_date),
        help='Select start and end dates. Backend uses month-level aggregation.',
    )

    if isinstance(selected_range, tuple) and len(selected_range) == 2:
        selected_start_date, selected_end_date = selected_range
    elif isinstance(selected_range, tuple) and len(selected_range) == 1:
        selected_start_date = selected_range[0]
        selected_end_date = selected_range[0]
    else:
        selected_start_date = selected_range
        selected_end_date = selected_range

    start_month = selected_start_date.strftime('%Y-%m')
    end_month = selected_end_date.strftime('%Y-%m')

    start_dt = datetime.strptime(start_month, '%Y-%m').date().replace(day=1)
    end_dt = datetime.strptime(end_month, '%Y-%m').date().replace(day=1)
    valid_range = selected_start_date <= selected_end_date and start_dt <= end_dt
    if valid_range:
        end_of_range = (end_dt + relativedelta(months=1)) - relativedelta(days=1)
        st.caption(
            f'Selected dates: {selected_start_date.isoformat()} to {selected_end_date.isoformat()}\n'
            f'Billing report period (month-based): {start_dt.isoformat()} to {end_of_range.isoformat()}'
        )
    else:
        st.error('Start date must be earlier than or equal to end date.')

    include_llm = st.checkbox('Generate LLM summary', value=True)
    include_advisor = st.checkbox('Include Azure Advisor recommendations', value=False)

    resource_groups = []
    if subscription_ids:
        try:
            ucp_resource_groups = fetch_ucp_resource_groups(tuple(subscription_ids))
            resource_groups = st.multiselect('Resource groups (UCP only)', options=ucp_resource_groups, default=[])
            if not ucp_resource_groups:
                st.caption('No resource groups with "ucp" found for the selected subscription IDs.')
        except Exception as exc:
            st.warning(f'Could not load resource groups from backend: {exc}')
    else:
        st.caption('Add subscription IDs to load UCP resource groups.')
    run = st.button('Generate monthly report', type='primary', disabled=not valid_range)


def call_report():
    payload = {
        'subscription_ids': subscription_ids,
        'resource_groups': resource_groups,
        'start_month': start_month,
        'end_month': end_month,
        'include_llm': include_llm,
        'include_advisor': include_advisor,
    }
    if not payload['subscription_ids']:
        st.error('Add at least one subscription ID.')
        return None
    response = requests.post(f'{API_BASE_URL}/api/reports/monthly', json=payload, timeout=600)
    if response.status_code >= 400:
        if response.status_code == 429:
            st.error('Azure throttling detected (429). Please retry in 30-60 seconds, reduce the date range, or select fewer subscriptions/resource groups.')
        else:
            st.error(response.text)
        return None
    return response.json()


if run:
    with st.spinner('Generating report...'):
        report = call_report()
    if report:
        st.success('Report generated')
        comparison = report.get('comparison') or {}
        delta_vs_previous = comparison.get('delta_vs_previous_month')
        forecast = comparison.get('forecast_next_month') or {}
        col1, col2, col3 = st.columns(3)
        col1.metric('Range', f"{report.get('start_month')} → {report.get('end_month')}")
        col2.metric('Total cost', f"{report.get('currency', '')} {report['total_cost']:,.2f}", delta=delta_label(delta_vs_previous))
        col3.metric('Resources with cost', len(report['resources']))

        resources_df = pd.DataFrame(report['resources'])
        owner_df = pd.DataFrame(report['by_owner'])
        service_df = pd.DataFrame(report['by_service'])
        anomalies_df = pd.DataFrame(report['anomalies'])
        recs_df = pd.DataFrame(report['recommendations'])
        trend_df = pd.DataFrame(comparison.get('total_trend', []))
        owner_trend_df = pd.DataFrame(comparison.get('owner_trend', []))
        owner_movers_df = pd.DataFrame(comparison.get('top_owner_movers', []))
        movers_df = pd.DataFrame(comparison.get('top_service_movers', []))
        analysis_items = comparison.get('analysis', [])

        tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs(['Overview', 'Resources', 'Anomalies', 'Recommendations', 'Comparison', 'LLM Summary'])

        with tab1:
            c1, c2 = st.columns(2)
            if not owner_df.empty:
                fig = px.pie(owner_df, names='name', values='cost', title='Cost by billed owner')
                c1.plotly_chart(fig, use_container_width=True)
            if not service_df.empty:
                fig = px.bar(service_df.head(15), x='cost', y='name', orientation='h', title='Top services by cost')
                fig.update_layout(yaxis={'categoryorder': 'total ascending'})
                c2.plotly_chart(fig, use_container_width=True)

            if not resources_df.empty:
                top_df = resources_df.head(20)
                fig = px.bar(top_df, x='total_cost', y='resource_name', color='owner', orientation='h', title='Top 20 resources by cost')
                fig.update_layout(yaxis={'categoryorder': 'total ascending'})
                st.plotly_chart(fig, use_container_width=True)

        with tab2:
            currency_label = report.get('currency', '')
            range_label = f"{report.get('start_month')}_{report.get('end_month')}"

            # Build a clean display/export dataframe
            resource_export_cols = ['resource_name', 'resource_group', 'subscription_id', 'owner', 'service_name', 'total_cost', 'currency', 'resource_type', 'location', 'resource_id']
            resource_display_df = resources_df[[c for c in resource_export_cols if c in resources_df.columns]].copy() if not resources_df.empty else resources_df

            # Summary row for total
            if not resource_display_df.empty and 'total_cost' in resource_display_df.columns:
                summary_row = {col: '' for col in resource_display_df.columns}
                summary_row['resource_name'] = '** TOTAL **'
                summary_row['total_cost'] = round(resource_display_df['total_cost'].sum(), 4)
                summary_row['currency'] = currency_label
                resource_export_df = pd.concat([resource_display_df, pd.DataFrame([summary_row])], ignore_index=True)
            else:
                resource_export_df = resource_display_df

            # By-owner summary
            owner_summary_df = pd.DataFrame(report.get('by_owner', []))

            dl_c1, dl_c2 = st.columns(2)
            dl_c1.download_button('⬇ Download resource cost CSV', resource_export_df.to_csv(index=False), file_name=f'azure_cost_resources_{range_label}.csv', mime='text/csv')
            if not owner_summary_df.empty:
                dl_c2.download_button('⬇ Download by-owner summary CSV', owner_summary_df.to_csv(index=False), file_name=f'azure_cost_by_owner_{range_label}.csv', mime='text/csv')

            show_tags = st.checkbox('Show raw tags column (for tag debugging)', value=False)
            display_df = resources_df if show_tags else resource_display_df
            st.dataframe(display_df, use_container_width=True, hide_index=True)

        with tab3:
            if anomalies_df.empty:
                st.info('No anomalies detected with current threshold.')
            else:
                st.download_button('⬇ Download anomalies CSV', anomalies_df.to_csv(index=False), file_name=f"azure_cost_anomalies_{report.get('start_month')}_{report.get('end_month')}.csv", mime='text/csv')
                st.dataframe(anomalies_df, use_container_width=True, hide_index=True)

        with tab4:
            if recs_df.empty:
                st.info('No recommendations returned.')
            else:
                # Priority filter
                priorities = ['All'] + sorted(recs_df['priority'].dropna().unique().tolist())
                selected_priority = st.selectbox('Filter by priority', priorities, index=0)
                filtered_recs = recs_df if selected_priority == 'All' else recs_df[recs_df['priority'] == selected_priority]

                # Summary metrics
                m1, m2, m3 = st.columns(3)
                m1.metric('Total recommendations', len(filtered_recs))
                high_count = len(filtered_recs[filtered_recs['priority'] == 'High']) if 'priority' in filtered_recs.columns else 0
                m2.metric('High priority', high_count)
                if 'estimated_savings_pct' in filtered_recs.columns:
                    avg_savings = filtered_recs['estimated_savings_pct'].dropna().mean()
                    m3.metric('Avg est. savings', f'{avg_savings:.0f}%' if not pd.isna(avg_savings) else 'N/A')

                st.download_button('⬇ Download recommendations CSV', filtered_recs.to_csv(index=False), file_name=f"azure_cost_recommendations_{report.get('start_month')}_{report.get('end_month')}.csv", mime='text/csv')

                # Column order for display
                rec_display_cols = ['priority', 'title', 'estimated_savings_pct', 'effort', 'source', 'action', 'resource_id']
                rec_display_df = filtered_recs[[c for c in rec_display_cols if c in filtered_recs.columns]]
                st.dataframe(rec_display_df, use_container_width=True, hide_index=True)

        with tab5:
            if trend_df.empty:
                st.info('Comparison data is unavailable for the selected report.')
            else:
                # Download CSVs for comparison data
                comp_dl1, comp_dl2 = st.columns(2)
                if not trend_df.empty:
                    comp_dl1.download_button('⬇ Download total trend CSV', trend_df.to_csv(index=False), file_name=f"azure_cost_trend_{report.get('start_month')}_{report.get('end_month')}.csv", mime='text/csv')
                if not owner_trend_df.empty:
                    comp_dl2.download_button('⬇ Download owner trend CSV', owner_trend_df.to_csv(index=False), file_name=f"azure_owner_trend_{report.get('start_month')}_{report.get('end_month')}.csv", mime='text/csv')
                trend_df['label'] = trend_df['month'].apply(month_label)
                fig = px.line(trend_df, x='label', y='total_cost', markers=True, title='Total cost trend')
                fig.update_layout(xaxis_title='Month', yaxis_title='Cost')
                st.plotly_chart(fig, use_container_width=True)

                if not owner_trend_df.empty:
                    owner_trend_df['label'] = owner_trend_df['month'].apply(month_label)
                    owner_fig = px.line(owner_trend_df, x='label', y='cost', color='name', markers=True, title='Owner cost trend')
                    owner_fig.update_layout(xaxis_title='Month', yaxis_title='Cost')
                    st.plotly_chart(owner_fig, use_container_width=True)

                if delta_vs_previous:
                    prev_col, curr_col, delta_col = st.columns(3)
                    prev_col.metric('Previous month cost', f"{report.get('currency', '')} {delta_vs_previous.get('previous', 0.0):,.2f}")
                    curr_col.metric('Current month cost', f"{report.get('currency', '')} {delta_vs_previous.get('current', 0.0):,.2f}")
                    delta_col.metric('Absolute change', f"{report.get('currency', '')} {delta_vs_previous.get('absolute_change', 0.0):,.2f}")

                if forecast:
                    st.subheader('Next-month forecast')
                    f1, f2, f3 = st.columns(3)
                    f1.metric('Forecast month', forecast.get('forecast_month', ''))
                    f2.metric('Predicted total cost', f"{report.get('currency', '')} {forecast.get('predicted_total_cost', 0.0):,.2f}", delta=delta_label((forecast or {}).get('delta_vs_latest')))
                    f3.metric('Recent average', f"{report.get('currency', '')} {forecast.get('recent_average', 0.0):,.2f}")
                    st.caption(f"Method: {forecast.get('basis', 'n/a')} • Slope: {forecast.get('trend_slope', 0.0):,.2f}")
                    if forecast.get('note'):
                        st.info(forecast['note'])

                if analysis_items:
                    st.subheader('Automated analysis')
                    for item in analysis_items:
                        st.markdown(f'- {item}')

                if owner_movers_df.empty:
                    st.info('No owner-level movement detected between the latest two months.')
                else:
                    st.subheader('Top owner movers vs previous month')
                    st.dataframe(owner_movers_df, use_container_width=True, hide_index=True)

                if movers_df.empty:
                    st.info('No service-level movement detected between the latest two months.')
                else:
                    st.subheader('Top service movers vs previous month')
                    st.dataframe(movers_df, use_container_width=True, hide_index=True)
                    mover_chart = px.bar(
                        movers_df.head(8),
                        x='absolute_change',
                        y='name',
                        orientation='h',
                        title='Top service movers',
                    )
                    mover_chart.update_layout(yaxis={'categoryorder': 'total ascending'})
                    st.plotly_chart(mover_chart, use_container_width=True)

        with tab6:
            st.markdown(report.get('llm_summary') or 'LLM summary disabled or unavailable.')
else:
    st.info('Enter subscriptions and click Generate monthly report.')
