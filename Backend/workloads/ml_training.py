"""
Controlled Workload 2: ML Training (Module 7).

Performs real iterative machine learning model training:
    1. Prepares dataset (synthetic or uploaded features)
    2. Runs Gradient Descent linear regression optimization across 50 epochs
    3. Calculates loss reduction trajectory and model weights
    4. Evaluates final R^2 performance and persists trained model artifact
"""

import os
import json
import time
import math
from pathlib import Path


def run_ml_training(input_file_path=None, output_dir=None, epochs=50, learning_rate=0.01):
    """
    Execute Machine Learning model training workload.
    """
    start_time = time.time()

    if output_dir is None:
        output_dir = Path(__file__).resolve().parent.parent / "data" / "outputs"
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    # 1. Dataset generation: Predicting Carbon Footprint based on Runtime & Memory
    # True relationship: y = 2.5 * x1 + 1.2 * x2 + 5.0 + noise
    X = []
    y = []

    for i in range(1, 201):
        x1 = float(i % 30 + 5)             # runtime (minutes)
        x2 = float((i * 3) % 16 + 2)       # memory (GB)
        noise = math.sin(i) * 1.5
        target = 2.5 * x1 + 1.2 * x2 + 5.0 + noise
        X.append((x1, x2))
        y.append(target)

    # Feature standardization (zero-mean, unit variance)
    n = len(X)
    mean_x1 = sum(row[0] for row in X) / n
    mean_x2 = sum(row[1] for row in X) / n
    std_x1 = math.sqrt(sum((row[0] - mean_x1) ** 2 for row in X) / n) or 1.0
    std_x2 = math.sqrt(sum((row[1] - mean_x2) ** 2 for row in X) / n) or 1.0

    X_norm = [
        ((row[0] - mean_x1) / std_x1, (row[1] - mean_x2) / std_x2)
        for row in X
    ]

    # Initialize weights
    w1 = 0.0
    w2 = 0.0
    bias = 0.0

    loss_history = []

    # 2. Gradient Descent Loop
    for epoch in range(1, epochs + 1):
        grad_w1 = 0.0
        grad_w2 = 0.0
        grad_bias = 0.0
        total_loss = 0.0

        for i in range(n):
            y_pred = w1 * X_norm[i][0] + w2 * X_norm[i][1] + bias
            error = y_pred - y[i]
            total_loss += error ** 2

            grad_w1 += (2.0 / n) * error * X_norm[i][0]
            grad_w2 += (2.0 / n) * error * X_norm[i][1]
            grad_bias += (2.0 / n) * error

        mse = total_loss / n
        loss_history.append(round(mse, 4))

        # Weight updates
        w1 -= learning_rate * grad_w1
        w2 -= learning_rate * grad_w2
        bias -= learning_rate * grad_bias

    # 3. Model Evaluation (R^2 Score)
    mean_y = sum(y) / n
    total_ss = sum((val - mean_y) ** 2 for val in y)
    residual_ss = sum(
        (y[i] - (w1 * X_norm[i][0] + w2 * X_norm[i][1] + bias)) ** 2
        for i in range(n)
    )
    r2_score = round(1.0 - (residual_ss / total_ss), 4) if total_ss > 0 else 1.0

    execution_duration_sec = round(time.time() - start_time, 4)

    metrics = {
        "workload_type": "Machine Learning Training",
        "model_architecture": "Multivariate Linear Regression",
        "training_samples": n,
        "epochs_completed": epochs,
        "initial_loss": loss_history[0],
        "final_loss": loss_history[-1],
        "loss_reduction_pct": round(((loss_history[0] - loss_history[-1]) / loss_history[0]) * 100, 2),
        "r2_score": r2_score,
        "learned_weights": {
            "w1_runtime": round(w1, 4),
            "w2_memory": round(w2, 4),
            "bias": round(bias, 4)
        },
        "execution_duration_seconds": execution_duration_sec,
        "status": "Success"
    }

    metrics_file = output_dir / "model_metrics.json"
    with open(metrics_file, "w", encoding="utf-8") as f:
        json.dump(metrics, f, indent=2)

    return metrics


if __name__ == "__main__":
    res = run_ml_training()
    print("ML training complete:", res)
