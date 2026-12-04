import argparse
import hashlib
import sqlite3
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from pathlib import Path

DB_PATH = Path('lineage_test.db')

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
  id        TEXT PRIMARY KEY,
  checksum  TEXT NOT NULL UNIQUE,
  path      TEXT NOT NULL,
  size      INTEGER,
  file_type TEXT
);

CREATE TABLE IF NOT EXISTS edges (
  src_id    TEXT NOT NULL REFERENCES files(id),
  dst_id    TEXT NOT NULL REFERENCES files(id),
  process   TEXT NOT NULL,
  PRIMARY KEY (src_id, dst_id)
) WITHOUT ROWID;

CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst_id);
"""

def connection_handler(path:Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    print("Connected to embedded DB")
    return conn

@contextmanager
def database_connection(path:Path) -> Generator[sqlite3.Connection]:
    conn = connection_handler(path)
    try:
        with conn:
            yield conn
    finally:
        conn.close()

def path_handler(input:list[Path] | Path) -> Iterator[Path] | list[Path]:
    if isinstance(input, list):
        return input
    else:
        return input.glob("*.fast5")

def checksum_handler(path:Path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def validate_inputs(conn:sqlite3.Connection, inputs:list[Path]) -> None | FileNotFoundError:
    """Runs input validation using DB queries, returns none of inputs exist, raises otherwise"""
    missing = []
    
    for i in inputs:
        row = conn.execute(
            "SELECT 1 FROM files WHERE id = ? AND path = ?",
            (i.name, str(i.resolve()))
        ).fetchone()
        if row is None:
            missing.append(i)
    
    if missing:
        raise ValueError(f"A given input does not exist in the table \n {missing}")
            

def manifest_handler(path:Path) -> list[Path]:
    entries = []
    with path.open("r", encoding="utf-8") as manifest:
        for line in manifest:
            entry = line.strip()
            if entry:
                file_path = Path(entry)
                if not file_path.is_absolute():
                    file_path = path.parent / file_path
                entries.append(file_path)
    if not entries:
        raise ValueError(f"No file paths found in manifest: {path}")
    return entries

def initialize_tables(path:Path) -> None:
    with database_connection(path) as conn:
        conn.executescript(SCHEMA)
        print("Tables initialized")


def enter_singletons(inputs:list[Path] | Iterator[Path]) -> None:
    """
    Fills the database tables with no-dependency files, does not affect the edge table.
    Table is protected from duplicate file entries using hash collisions.
    """
    with database_connection(DB_PATH) as conn:
        for i, f in enumerate(inputs):
            if f.exists():
                try:
                    checksum = checksum_handler(f)
                    conn.execute(
                        "INSERT INTO files (id, checksum, path, size, file_type) VALUES (?, ?, ?, ?, ?)",
                        (f.name, checksum, str(f.resolve()), f.stat().st_size, f.suffix)
                    )
                    print(f"Added {i + 1} file(s) to the database")
                except sqlite3.IntegrityError:
                    print(f"SHA-256 hash already exists for file {f}, skipping this file")
            else:
                raise FileNotFoundError(f"Missing file in input manifest at {f}")
            
def log_process(inputs:list[Path], outputs:list[Path], process:str) -> None:
    """
    Adds a process to the database, inputs are expected to already exist
    outputs will be added while enforcing unique hashes. Connections are drawn after
    outputs are added.
    """
    with database_connection(DB_PATH) as conn:
        validate_inputs(conn, inputs)
        
        for o in outputs:
            try:
                checksum = checksum_handler(o)
                conn.execute(
                    "INSERT INTO files (id, checksum, path, size, file_type) VALUES (?, ?, ?, ?, ?)",
                    (o.name, checksum, str(o.resolve()), o.stat().st_size, o.suffix)
                )
            except sqlite3.IntegrityError:
                print(f"SHA-256 hash already exists for file {o}, skipping this file")

        for o in outputs:
            for i in inputs:
                conn.execute(
                    "INSERT INTO edges (src_id, dst_id, process) VALUES (?, ?, ?)",
                    (i.name, o.name, process)
                )
    print("Committed changes to DB")

def delete_node(path:Path):
    with database_connection(DB_PATH) as conn:
        row = conn.execute(
            "SELECT id FROM files WHERE path = ?",
            (str(path.resolve()),),
        ).fetchone()

        if row is None:
            raise ValueError(f"Requested node for deletion does not exist in the file table: {path}")
        
        node_id = row[0]
        conn.execute(
            "DELETE FROM edges WHERE src_id = ? OR dst_id = ?",
            (node_id, node_id)
        )
        conn.execute(
            "DELETE FROM files WHERE id = ?",
            (node_id,)
        )
    print(f"Deletion committed to table for node: {node_id}")

def print_lineage(target:Path) -> None:
    with database_connection(DB_PATH) as conn:
        rows = conn.execute(
            "SELECT id, path FROM files WHERE path = ?",
            (str(target.resolve()),),
        ).fetchall()
        if not rows:
            rows = conn.execute(
                "SELECT id, path FROM files WHERE id = ?",
                (target.name,),
            ).fetchall()

        if not rows:
            raise ValueError(f"File is not registered in the database: {target}")
        if len(rows) > 1:
            raise ValueError(f"File path is ambiguous in the database: {target}")

        target_id, target_path = rows[0]
        lineage = conn.execute(
            """
            WITH RECURSIVE lineage(src_id, dst_id, process) AS (
                SELECT src_id, dst_id, process
                FROM edges
                WHERE dst_id = ?

                UNION

                SELECT e.src_id, e.dst_id, e.process
                FROM edges AS e
                JOIN lineage AS l ON e.dst_id = l.src_id
            )
            SELECT src.path, lineage.process, dst.path
            FROM lineage
            JOIN files AS src ON src.id = lineage.src_id
            JOIN files AS dst ON dst.id = lineage.dst_id
            ORDER BY src.path, dst.path, lineage.process
            """,
            (target_id,),
        ).fetchall()

    print(f"Lineage for {target_path}:")
    if not lineage:
        print("  No upstream lineage recorded.")
        return
    for input_path, process, output_path in lineage:
        print(f"  {input_path} --[{process}]--> {output_path}")

def cmd_init(args):
    """Command adaptor for database initialization, only for argparse dispatcher use"""
    initialize_tables(DB_PATH)

def cmd_fill(args):
    """Command adaptor for fill command, only for argprase dispatcher use"""
    if args.dir is not None:
        inputs = path_handler(args.dir)
    else:
        inputs = args.inputs
        
    enter_singletons(inputs)

def cmd_log(args):
    """Command adaptor for log command, only for argparse dispatcher use"""
    if args.inputs is not None:
        inputs = args.inputs
    else:
        inputs = manifest_handler(args.input_manifest)
    
    if args.outputs is not None:
        outputs = args.outputs
    else:
        outputs = manifest_handler(args.output_manifest)

    log_process(inputs, outputs, args.process)

def cmd_delete(args):
    """Command adaptor for delete command, only for argparse dispatcher use"""
    delete_node(args.path)

def cmd_query(args):
    """Command adaptor for lineage queries, only for argparse dispatcher use"""
    if args.name is not None:
        print_lineage(args.name)
    else:
        for target in manifest_handler(args.man):
            print_lineage(target)

def main() -> None:
    parser = argparse.ArgumentParser("LineageDB")
    subparser = parser.add_subparsers(dest="subcommand", required=True)
    
    # Database initialization
    init = subparser.add_parser("init", help="Initialize database file and tables at empty state")
    init.set_defaults(func=cmd_init)

    # Filling dependency free files
    fill = subparser.add_parser("fill", help="Add dependency free files to the tables, used for the files you start with")
    fill_inputs = fill.add_mutually_exclusive_group(required=True)
    fill_inputs.add_argument("--inputs", nargs="+", type=Path)
    fill_inputs.add_argument("--dir", type=Path, help="Directory of files to recursively search, use in lieu of --inputs")
    fill.set_defaults(func=cmd_fill)

    # Main Functionality for handling process inputs
    log = subparser.add_parser("log", help="Log entires in the table")
    log.add_argument("--process", type=str, help="Tool used to complete this step")
    inputs = log.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--inputs", nargs="+", type=Path, help="Space separated list of file paths")
    inputs.add_argument("--input_manifest", type=Path, help="Manifest file of input paths")
    outputs = log.add_mutually_exclusive_group(required=True)
    outputs.add_argument("--outputs", nargs="+", type=Path, help="Space separated list of output paths")
    outputs.add_argument("--output_manifest", type=Path, help="Manifest file of output paths")
    log.set_defaults(func=cmd_log)

    # Node deletion
    delete = subparser.add_parser("delete", help="Remove a file node from the graph")
    delete.add_argument("--path", type=Path, required=True)
    delete.set_defaults(func=cmd_delete)

    query = subparser.add_parser("query", help="Query a filename or manifest of filenames to return the lieage of")
    names = query.add_mutually_exclusive_group(required=True)
    names.add_argument("--name", type=Path, help="Name of the file you are trying to query")
    names.add_argument("--man", type=Path, help="Manifest of requested files")
    query.set_defaults(func=cmd_query)


    args = parser.parse_args()

    try:
        args.func(args)
    except (ValueError, FileNotFoundError, FileExistsError, sqlite3.Error, OSError) as e:
        parser.exit(1, f"{parser.prog}: a requested function returned the following error from which it could not recover: {e}")

if __name__ == "__main__":
    main()