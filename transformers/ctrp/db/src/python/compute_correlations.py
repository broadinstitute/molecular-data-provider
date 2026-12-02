#!/usr/bin/env python3
"""
Compute compound-to-compound correlations across cell lines from CTRP AUC data.

Raw data format:
- Tab-separated file with columns: index_cpd, index_ccl, area_under_curve
- Each row represents the activity (AUC) for a compound-cell line pair

Output format:
- CSV file with compound-to-compound correlation statistics
"""

import argparse
import numpy as np
import pandas as pd
from scipy.stats import norm, pearsonr


def load_data(input_file):
    """
    Load AUC data from tab-separated file.
    
    Expected columns: experiment_id, master_cpd_id, area_under_curve
    
    Args:
        input_file: Path to tab-separated input file
    
    Returns:
        data: DataFrame with columns [master_cpd_id, experiment_id, area_under_curve]
    """
    print(f"Loading data from {input_file}...")
    data = pd.read_csv(input_file, sep='\t')
    
    print(f"Loaded {len(data)} records")
    print(f"Unique compounds: {data['master_cpd_id'].nunique()}")
    print(f"Unique cell lines: {data['experiment_id'].nunique()}")
    return data


def create_compound_matrix(data):
    """
    Create a compound × cell-line matrix of AUC values.
    
    Args:
        data: DataFrame with columns [master_cpd_id, experiment_id, area_under_curve]
    
    Returns:
        matrix: 2D array where rows are compounds, columns are cell lines
        cpd_ids: Array of compound IDs (in order of matrix rows)
        ccl_ids: Array of cell line IDs (in order of matrix columns)
    """
    print("Creating compound × cell-line matrix...")
    
    cpd_ids = sorted(data['master_cpd_id'].unique())
    ccl_ids = sorted(data['experiment_id'].unique())
    
    # Create a pivot table
    matrix = data.pivot_table(
        index='master_cpd_id',
        columns='experiment_id',
        values='area_under_curve',
        fill_value=np.nan
    )
    
    # Reorder to match sorted IDs
    matrix = matrix.reindex(cpd_ids).reindex(columns=ccl_ids)
    
    print(f"Matrix shape: {matrix.shape} (compounds × cell lines)")
    return matrix.values, np.array(cpd_ids), np.array(ccl_ids)


def pearson_correlation_stats(x, y):
    """
    Compute Pearson correlation and related statistics.
    
    Args:
        x, y: Arrays with AUC values for two compounds
    
    Returns:
        Dictionary with correlation statistics or None if insufficient data
    """
    # Use only samples where both compounds have values
    valid_mask = ~(np.isnan(x) | np.isnan(y))
    x_valid = x[valid_mask]
    y_valid = y[valid_mask]
    
    n_samples = len(x_valid)
    
    # Need at least 3 samples for meaningful correlation
    if n_samples < 3:
        return None
    
    # Compute Pearson correlation
    cor, p_value = pearsonr(x_valid, y_valid)
    
    # Linear regression
    coeffs = np.polyfit(x_valid, y_valid, 1)
    slope, intercept = coeffs
    
    # Root mean square error
    y_pred = np.polyval(coeffs, x_valid)
    rmse = np.sqrt(np.mean((y_valid - y_pred) ** 2))
    
    # Fisher z-transformation with numerical stability
    cor_clipped = np.clip(cor, -0.9999, 0.9999)
    z = 0.5 * np.log((1 + cor_clipped) / (1 - cor_clipped))
    # Fisher z-score (standardized)
    fisher_ztr = z * np.sqrt(n_samples - 3)
    
    return {
        'pearson_cor': cor,
        'fisher_ztr': fisher_ztr,
        'num_samples': n_samples,
        'slope': slope,
        'intercept': intercept,
        'rmse': rmse,
        'p_value': p_value
    }


def compute_all_correlations(matrix, cpd_ids):
    """
    Compute correlations for all pairs of compounds.
    
    Args:
        matrix: 2D array where rows are compounds, columns are cell lines
        cpd_ids: Array of compound IDs (in order of matrix rows)
    
    Returns:
        List of dictionaries with correlation results
    """
    n_cpds = matrix.shape[0]
    results = []
    
    print(f"Computing pairwise correlations for {n_cpds} compounds...")
    
    for i in range(n_cpds):
        if (i + 1) % 500 == 0:
            print(f"  Processed {i + 1}/{n_cpds} compounds...")
        
        for j in range(i + 1, n_cpds):
            stats = pearson_correlation_stats(matrix[i, :], matrix[j, :])
            
            if stats is not None:
                stats['row_cpd_id'] = cpd_ids[i]
                stats['col_cpd_id'] = cpd_ids[j]
                results.append(stats)
    
    print(f"Computed {len(results)} correlations")
    return results


def robust_z_score(values):
    """
    Compute robust z-scores using median absolute deviation (MAD).
    More robust to outliers than standard z-scores.
    
    Args:
        values: Array of values
    
    Returns:
        Array of robust z-scores
    """
    median = 0
    mad = np.median(np.abs(values - median))
    if mad == 0:
        mad = 1e-8  # Avoid division by zero
    # 1.4826 is the normalization constant for MAD under normal distribution
    z_scores = (values - median) / (mad * 1.4826)
    return z_scores


def robust_p_values(values):
    """
    Compute two-tailed p-values from robust z-scores.
    Uses numerically stable survival function for better precision.
    
    Args:
        values: Array of values
    
    Returns:
        Array of p-values
    """
    z_scores = robust_z_score(values)
    # Use survival function (norm.sf) which is more numerically stable than 1 - norm.cdf
    # Two-tailed p-value: 2 * P(Z >= |z|)
    p_values = 2 * norm.sf(np.abs(z_scores))
    return p_values


def apply_fdr_correction(results_df, p_values):
    """
    Apply FDR correction to p-values using Benjamini-Hochberg method.
    
    Args:
        results_df: DataFrame with correlation results
        p_values: Array of p-values to correct
    
    Returns:
        DataFrame with FDR-corrected q-values added
    """
    print("Applying FDR correction...")
    
    n = len(p_values)
    sorted_idx = np.argsort(p_values)
    sorted_p = p_values[sorted_idx]
    
    # Benjamini-Hochberg correction: work backwards from largest p-value
    fdr_pvals = np.ones_like(sorted_p)
    min_val = sorted_p[-1]
    for i in range(n - 1, -1, -1):
        min_val = min(min_val, sorted_p[i] * n / (i + 1))
        fdr_pvals[i] = min_val
    
    # Ensure q-values are monotonically increasing and bounded to [0, 1]
    fdr_pvals = np.clip(fdr_pvals, 0, 1)
    
    # Unsort back to original order
    unsort_idx = np.argsort(sorted_idx)
    results_df['robust_z_fdr'] = fdr_pvals[unsort_idx]
    
    return results_df


def save_results(results_df, output_file):
    """
    Save correlation results to TSV file.
    
    Args:
        results_df: DataFrame with correlation results
        output_file: Path to output TSV file
    """
    print(f"Saving results to {output_file}...")
    
    # Select and order columns
    output_cols = [
        'fisher_ztr', 'pearson_cor', 'num_samples', 'robust_z_fdr',
        'slope', 'intercept', 'rmse',
        'row_cpd_id', 'col_cpd_id'
    ]
    
    results_df_output = results_df[output_cols].copy()
    
    # Sort by Fisher z-transformed correlation (descending) for consistency
    results_df_output = results_df_output.sort_values(
        'fisher_ztr',
        ascending=False
    ).reset_index(drop=True)
    
    # Save to TSV
    results_df_output.to_csv(output_file, sep='\t', index=False)
    print(f"Saved {len(results_df_output)} rows")


def main():
    parser = argparse.ArgumentParser(
        description="Compute compound-to-compound correlations from CTRP v2.0 AUC data"
    )
    parser.add_argument(
        '-i', '--input',
        default='data/download/CTRPv2.0_2015_ctd2_ExpandedDataset/v20.data.curves_post_qc.txt',
        help='Input file with AUC data (compound, cell-line, activity)'
    )
    parser.add_argument(
        '-o', '--output',
        default='data/v2.0/CTRPv2.0_correlations.tsv',
        help='Output TSV file with correlation statistics'
    )
    
    args = parser.parse_args()
    
    # Load data
    data = load_data(args.input)
    
    # Create compound matrix
    matrix, cpd_ids, ccl_ids = create_compound_matrix(data)
    
    # Compute correlations
    results = compute_all_correlations(matrix, cpd_ids)
    
    # Convert to DataFrame
    results_df = pd.DataFrame(results)
    
    # Apply FDR correction
    p_values = robust_p_values(results_df['fisher_ztr'].values)
    results_df = apply_fdr_correction(results_df, p_values)
    
    # Save results
    save_results(results_df, args.output)
    
    print("Done!")


if __name__ == '__main__':
    main()
