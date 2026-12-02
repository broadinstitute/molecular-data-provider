#!/usr/bin/env python3
"""
Build CTRP SQLite database from metadata and correlation files.

This script reads CTRP v2.0 compound metadata and correlation data,
and builds an SQLite database with the following tables:
  - COMPOUND: compound information including structure data
  - CONTEXT: cell line context (single "all cell lines" context)
  - CORRELATION: pairwise compound correlations across the context
"""

import argparse
import sqlite3
import sys
from pathlib import Path


def format_value(value):
    """
    Format a value for SQL insertion, escaping single quotes.
    
    Args:
        value: String or None value to format
    
    Returns:
        SQL-safe string: 'value' with quotes escaped, or NULL for None/empty strings
    """
    if value is None or value == '':
        return 'NULL'
    # Escape single quotes by doubling them
    escaped = value.replace("'", "''")
    return f"'{escaped}'"


def create_db(db_path):
    """
    Create database connection and initialize schema.
    
    Args:
        db_path: Path to SQLite database file
    
    Returns:
        Connection object
    """
    conn = sqlite3.connect(str(db_path))
    conn.execute('PRAGMA foreign_keys = ON')
    
    # Create COMPOUND table
    conn.execute('''
        CREATE TABLE IF NOT EXISTS COMPOUND (
            CPD_ID        INTEGER PRIMARY KEY NOT NULL UNIQUE,
            COMPOUND_NAME TEXT    NOT NULL COLLATE NOCASE UNIQUE,
            BROAD_CPD_ID  TEXT    NOT NULL COLLATE NOCASE UNIQUE,
            PUBCHEM_CID   TEXT    NOT NULL,
            SMILES        TEXT    NOT NULL,
            INCHI         TEXT    UNIQUE,
            INCHI_KEY     TEXT
        )
    ''')
    
    # Create CONTEXT table
    conn.execute('''
        CREATE TABLE IF NOT EXISTS CONTEXT (
            CONTEXT_ID    INTEGER PRIMARY KEY NOT NULL UNIQUE,
            CONTEXT_NAME  TEXT    NOT NULL UNIQUE COLLATE NOCASE
        )
    ''')
    
    # Create CORRELATION table
    conn.execute('''
        CREATE TABLE IF NOT EXISTS CORRELATION (
            CORRELATION_ID     INTEGER PRIMARY KEY NOT NULL,
            CPD_ID_1           INTEGER NOT NULL,
            CPD_ID_2           INTEGER NOT NULL,
            CONTEXT_ID         INTEGER NOT NULL,
            N_SAMPLES          INTEGER NOT NULL,
            CORRELATION_VALUE  REAL    NOT NULL,
            FISHER_Z           REAL    NOT NULL,
            FDR                REAL    NOT NULL,
            FOREIGN KEY(CPD_ID_1) REFERENCES COMPOUND(CPD_ID),
            FOREIGN KEY(CPD_ID_2) REFERENCES COMPOUND(CPD_ID),
            FOREIGN KEY(CONTEXT_ID) REFERENCES CONTEXT(CONTEXT_ID)
        )
    ''')
    
    conn.commit()
    return conn


def load_compounds(conn, compound_file):
    """
    Load compounds from metadata file into COMPOUND table.
    
    Expected format (tab-separated):
      cpdId, name, broadCpdId, cid, smiles, inchi, inchikey
    
    Args:
        conn: SQLite connection
        compound_file: Path to compound metadata file
    
    Returns:
        Set of compound IDs that were successfully loaded
    """
    print(f"Loading compounds from {compound_file}...")
    
    compound_ids = set()
    with open(compound_file, 'r') as f:
        lines = f.readlines()
        
        # Check header
        header = lines[0].strip()
        expected_header = 'cpdId\tname\tbroadCpdId\tcid\tsmiles\tinchi\tinchikey'
        if header != expected_header:
            raise ValueError(f"Wrong file format. Expected: {expected_header}\nGot: {header}")
        
        # Parse and insert each compound
        for line_num, line in enumerate(lines[1:], start=2):
            line = line.rstrip('\n')
            fields = line.split('\t')
            
            if len(fields) != 7:
                print(f"Warning: Line {line_num} has {len(fields)} fields, expected 7. Skipping.")
                continue
            
            cpd_id, name, broad_cpd_id, cid, smiles, inchi, inchikey = fields
            
            try:
                cpd_id = int(cpd_id)
                
                # Only insert if we have CID and InChI and InChIKey
                if cid and inchi and inchikey:
                    sql = f'''
                        INSERT INTO COMPOUND 
                        (CPD_ID, COMPOUND_NAME, BROAD_CPD_ID, PUBCHEM_CID, SMILES, INCHI, INCHI_KEY)
                        VALUES ({cpd_id}, {format_value(name)}, {format_value(broad_cpd_id)}, 
                                {format_value(cid)}, {format_value(smiles)}, {format_value(inchi)}, 
                                {format_value(inchikey)})
                    '''
                    conn.execute(sql)
                    compound_ids.add(cpd_id)
            except (ValueError, sqlite3.IntegrityError) as e:
                print(f"Error processing line {line_num}: {e}")
                continue
    
    conn.commit()
    print(f"Loaded {len(compound_ids)} compounds")
    return compound_ids


def load_context(conn, context_id=1, context_name='pan-cancer (all lines)'):
    """
    Insert a single context row (pan-cancer - all cell lines).
    
    Args:
        conn: SQLite connection
        context_id: ID for the context
        context_name: Name for the context
    """
    print(f"Inserting context: {context_name}")
    sql = f'''
        INSERT INTO CONTEXT (CONTEXT_ID, CONTEXT_NAME)
        VALUES ({context_id}, {format_value(context_name)})
    '''
    conn.execute(sql)
    conn.commit()


def load_correlations(conn, correlation_file, compound_ids, context_id=1):
    """
    Load correlations from file into CORRELATION table.
    
    Expected format (tab-separated):
      fisher_ztr, pearson_cor, num_samples, robust_z_fdr, slope, intercept, rmse, row_cpd_id, col_cpd_id
    
    Only correlations where both compounds exist in COMPOUND table are inserted.
    
    Args:
        conn: SQLite connection
        correlation_file: Path to correlations file
        compound_ids: Set of valid compound IDs
        context_id: Context ID to use for all correlations
    """
    print(f"Loading correlations from {correlation_file}...")
    
    correlation_count = 0
    skipped_count = 0
    
    with open(correlation_file, 'r') as f:
        lines = f.readlines()
        
        # Check header
        header = lines[0].strip()
        expected_header = 'fisher_ztr\tpearson_cor\tnum_samples\trobust_z_fdr\tslope\tintercept\trmse\trow_cpd_id\tcol_cpd_id'
        if header != expected_header:
            raise ValueError(f"Wrong file format. Expected: {expected_header}\nGot: {header}")
        
        # Parse and insert each correlation
        for line_num, line in enumerate(lines[1:], start=2):
            line = line.rstrip('\n')
            fields = line.split('\t')
            
            if len(fields) != 9:
                print(f"Warning: Line {line_num} has {len(fields)} fields, expected 9. Skipping.")
                skipped_count += 1
                continue
            
            try:
                fisher_z = float(fields[0])
                correlation = float(fields[1])
                n_samples = int(fields[2])
                fdr = float(fields[3])
                # slope = float(fields[4])  # Not used in DB
                # intercept = float(fields[5])  # Not used in DB
                # rmse = float(fields[6])  # Not used in DB
                cpd_id_1 = int(fields[7])
                cpd_id_2 = int(fields[8])
                
                # Only insert if both compounds exist
                if cpd_id_1 in compound_ids and cpd_id_2 in compound_ids:
                    correlation_id = correlation_count + 1
                    sql = f'''
                        INSERT INTO CORRELATION 
                        (CORRELATION_ID, CPD_ID_1, CPD_ID_2, CONTEXT_ID, N_SAMPLES, 
                         CORRELATION_VALUE, FISHER_Z, FDR)
                        VALUES ({correlation_id}, {cpd_id_1}, {cpd_id_2}, {context_id}, 
                                {n_samples}, {correlation}, {fisher_z}, {fdr})
                    '''
                    conn.execute(sql)
                    correlation_count += 1
                else:
                    skipped_count += 1
            except (ValueError, sqlite3.IntegrityError) as e:
                print(f"Error processing line {line_num}: {e}")
                skipped_count += 1
                continue
    
    conn.commit()
    print(f"Loaded {correlation_count} correlations ({skipped_count} skipped due to missing compounds)")


def create_indexes(conn):
    """
    Create indexes on tables for query performance.
    
    Args:
        conn: SQLite connection
    """
    print("Creating indexes...")
    
    indexes = [
        ('COMPOUND', 'CPD_ID', True),
        ('COMPOUND', 'INCHI', True),
        ('COMPOUND', 'INCHI_KEY', False),
        ('CONTEXT', 'CONTEXT_ID', True),
        ('CONTEXT', 'CONTEXT_NAME', True),
        ('CORRELATION', 'CPD_ID_1', False),
        ('CORRELATION', 'CONTEXT_ID', False),
    ]
    
    for table, column, unique in indexes:
        index_name = f"{table}_{column}_IDX"
        unique_str = 'UNIQUE ' if unique else ''
        sql = f"CREATE {unique_str}INDEX IF NOT EXISTS {index_name} ON {table} ({column})"
        conn.execute(sql)
    
    conn.commit()
    print("Indexes created")


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="Build CTRP SQLite database from compound metadata and correlation data"
    )
    parser.add_argument(
        '-o', '--output',
        default='data/v2.0/CTRP.sqlite',
        help='Output SQLite database file (default: data/v2.0/CTRP.sqlite)'
    )
    parser.add_argument(
        '-c', '--compounds',
        default='data/v2.0/CTRPv2.0_compound_metadata_ids.txt',
        help='Input compound metadata file (default: data/v2.0/CTRPv2.0_compound_metadata_ids.txt)'
    )
    parser.add_argument(
        '-r', '--correlations',
        default='data/v2.0/CTRPv2.0_correlations.tsv',
        help='Input correlation file (default: data/v2.0/CTRPv2.0_correlations.tsv)'
    )
    
    args = parser.parse_args()
    
    db_path = Path(args.output)
    compound_file = Path(args.compounds)
    correlation_file = Path(args.correlations)
    
    # Validate input files exist
    if not compound_file.exists():
        print(f"Error: Compound file not found: {compound_file}")
        sys.exit(1)
    if not correlation_file.exists():
        print(f"Error: Correlation file not found: {correlation_file}")
        sys.exit(1)
    
    # Create output directory if needed
    db_path.parent.mkdir(parents=True, exist_ok=True)
    
    try:
        # Remove existing database if present
        if db_path.exists():
            print(f"Removing existing database: {db_path}")
            db_path.unlink()
        
        # Build database
        conn = create_db(db_path)
        compound_ids = load_compounds(conn, compound_file)
        load_context(conn)
        load_correlations(conn, correlation_file, compound_ids)
        create_indexes(conn)
        conn.close()
        
        print(f"Database successfully created: {db_path}")
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == '__main__':
    main()
