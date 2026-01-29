#!/usr/bin/env python3
"""
Complex script for testing PDB debugger MCP.
Has multiple functions, loops, nested logic - ~200 lines.
"""

import time
from typing import List, Dict, Any

# Configuration
CONFIG = {
    "batch_size": 10,
    "max_retries": 3,
    "timeout": 5.0,
    "debug": True
}

class DataProcessor:
    """Processes batches of data."""

    def __init__(self, name: str):
        self.name = name
        self.processed_count = 0
        self.errors: List[str] = []
        self.results: List[Dict[str, Any]] = []

    def validate_item(self, item: Dict[str, Any]) -> bool:
        """Validate a single item."""
        if "id" not in item:
            return False
        if "value" not in item:
            return False
        if item["value"] < 0:
            return False
        return True

    def transform_item(self, item: Dict[str, Any]) -> Dict[str, Any]:
        """Transform a single item."""
        return {
            "id": item["id"],
            "original_value": item["value"],
            "squared": item["value"] ** 2,
            "doubled": item["value"] * 2,
            "label": f"item_{item['id']}"
        }

    def process_batch(self, batch: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Process a batch of items."""
        results = []
        for item in batch:
            if self.validate_item(item):
                transformed = self.transform_item(item)
                results.append(transformed)
                self.processed_count += 1
            else:
                self.errors.append(f"Invalid item: {item}")
        return results

    def get_summary(self) -> Dict[str, Any]:
        """Get processing summary."""
        return {
            "processor": self.name,
            "processed": self.processed_count,
            "errors": len(self.errors),
            "total_results": len(self.results)
        }


def generate_test_data(count: int) -> List[Dict[str, Any]]:
    """Generate test data items."""
    data = []
    for i in range(count):
        # Some items will be invalid (negative values)
        value = i - 5 if i % 7 == 0 else i * 2
        data.append({
            "id": i,
            "value": value,
            "timestamp": time.time()
        })
    return data


def chunk_data(data: List[Any], chunk_size: int) -> List[List[Any]]:
    """Split data into chunks."""
    chunks = []
    for i in range(0, len(data), chunk_size):
        chunk = data[i:i + chunk_size]
        chunks.append(chunk)
    return chunks


def process_all_data(data: List[Dict[str, Any]], batch_size: int) -> Dict[str, Any]:
    """Main processing function."""
    processor = DataProcessor("main_processor")

    # Split into batches
    batches = chunk_data(data, batch_size)

    print(f"Processing {len(data)} items in {len(batches)} batches...")

    # Process each batch
    for batch_num, batch in enumerate(batches):
        print(f"  Batch {batch_num + 1}/{len(batches)}: {len(batch)} items")

        batch_results = processor.process_batch(batch)
        processor.results.extend(batch_results)

        # Simulate some work
        time.sleep(0.01)

    return processor.get_summary()


def analyze_results(results: Dict[str, Any]) -> None:
    """Analyze and print results."""
    print("\n=== ANALYSIS ===")
    print(f"Processor: {results['processor']}")
    print(f"Processed: {results['processed']} items")
    print(f"Errors: {results['errors']}")
    print(f"Success rate: {results['processed'] / (results['processed'] + results['errors']) * 100:.1f}%")


def run_multiple_passes(num_passes: int, items_per_pass: int) -> List[Dict[str, Any]]:
    """Run multiple processing passes."""
    all_summaries = []

    for pass_num in range(num_passes):
        print(f"\n--- Pass {pass_num + 1}/{num_passes} ---")

        # Generate fresh data for each pass
        data = generate_test_data(items_per_pass)

        # Process it
        summary = process_all_data(data, CONFIG["batch_size"])
        all_summaries.append(summary)

        # Quick analysis
        analyze_results(summary)

    return all_summaries


def final_report(summaries: List[Dict[str, Any]]) -> None:
    """Generate final report."""
    print("\n" + "=" * 50)
    print("FINAL REPORT")
    print("=" * 50)

    total_processed = sum(s["processed"] for s in summaries)
    total_errors = sum(s["errors"] for s in summaries)

    print(f"Total passes: {len(summaries)}")
    print(f"Total processed: {total_processed}")
    print(f"Total errors: {total_errors}")
    print(f"Overall success rate: {total_processed / (total_processed + total_errors) * 100:.1f}%")

    print("\nPer-pass breakdown:")
    for i, summary in enumerate(summaries):
        print(f"  Pass {i+1}: {summary['processed']} processed, {summary['errors']} errors")

    print("\nDone!")


def main():
    """Main entry point."""
    print("=" * 50)
    print("COMPLEX DATA PROCESSOR TEST")
    print("=" * 50)
    print(f"Config: {CONFIG}")

    # Run 3 passes with 50 items each
    summaries = run_multiple_passes(num_passes=3, items_per_pass=50)

    # Final report
    final_report(summaries)

    return summaries


if __name__ == "__main__":
    result = main()
    print(f"\nReturned {len(result)} summaries")
