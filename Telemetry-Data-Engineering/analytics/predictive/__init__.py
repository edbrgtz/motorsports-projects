"""Predictive analytics (Stage 5B).

End-to-end ML on telemetry: feature engineering from lap_metrics +
raw samples, four named predictors (lap time, tire life, battery,
overheating), and a strategy simulator that uses them together to
rank pit-stop / energy plans.

Models persist to disk via joblib; the REST surface and the dashboard
just load + call `predict()`.
"""
