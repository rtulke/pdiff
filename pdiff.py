#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Image Comparison Tool

The script 'pdiff' compares images based on a perceptual hash from the imagehash library.

Features:
 - Comparison of multiple images
 - Comparison of two specific images
 - Comparison of all images in a directory including its subdirectories
 - Selectable perceptual hash method (average hash, difference hash, pHash)
 - Support for various image formats (JPG, PNG, BMP, GIF, TIFF, WEBP, PPM)
 - Display of percentage deviation
 - Filtering of similar images (5% or less difference)
 - Table output of results
    - Display of file size
    - Display of pixel size
    - Display of hash values (MD5, SHA256, etc.)
    - Display of comparison time per image pair
    - Display of an ID column with sequential numbering
- Generation of reports in HTML format for better visual representation
- Export formats (HTML, CSV, JSON)
- Statistical output for comparisons (performance, number of comparisons, etc.)
- Support for various hash algorithms (MD5, SHA256, etc.)

Author: Robert Tulke
Date: 2024-11-08
"""


import os
import sys
import hashlib
import argparse
import time
import json
import csv
import html
import urllib.parse
from PIL import Image
import imagehash
import concurrent.futures
from tabulate import tabulate 

# Perceptual hash methods (all produce a 64-bit hash)
HASH_METHODS = {
    'ahash': imagehash.average_hash,
    'dhash': imagehash.dhash,
    'phash': imagehash.phash,
}

# Supported image formats
SUPPORTED_FORMATS = ['.jpg', '.jpeg', '.png', '.bmp', '.gif', '.tiff', '.webp', '.ppm']

# Functions to convert bytes into a human-readable format
def human_readable_size(size, decimal_places=2):
    """Convert bytes into a human-readable format (KB, MB, etc.)."""
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:              # Units for file size
        if size < 1024.0:                                   # Size less than 1024 bytes
            return f"{size:.{decimal_places}f} {unit}"      # Return size and unit
        size /= 1024.0                                      # Divide size by 1024

# Function to calculate the hash value for a file
def calculate_hash(file_path, hash_algorithm):
    """Calculate the hash for the file at the given path using the specified hash algorithm."""
    hash_func = hashlib.new(hash_algorithm)                 # Select hash algorithm 
    with open(file_path, "rb") as f:                        # Open file in binary mode
        for byte_block in iter(lambda: f.read(4096), b""):  # Read file in blocks of 4096 bytes
            hash_func.update(byte_block)                    # Calculate hash for each block
    if hash_func.name.startswith('shake_'):                 # SHAKE has a variable output size, use twice the security level
        return hash_func.hexdigest(32 if hash_func.name == 'shake_128' else 64)
    return hash_func.hexdigest()                            # Return hash value as hexadecimal number

# Function to determine image dimensions
def get_image_dimensions(file_path):
    """Get the dimensions (width x height) of the image."""
    with Image.open(file_path) as img:                      # Open image with Pillow
        return img.size  # Returns (width, height)          # Return image size

# Class for comparing images
class ImageComparator:
    # Constructor of the ImageComparator class
    def __init__(self, input_paths, percent=100, similar=False, output_file=None, output_format=None, show_time=False, show_table=False, show_id=False, hash_algorithm=None, show_pixel_size=False, show_file_size=False, show_stats=False, hash_method='ahash', recursive=False):
        self.input_paths = input_paths                      # The paths to the input images    
        self.percent = percent                              # Maximum difference in percent for a pair to be reported
        self.similar = similar                              # Only report similar images (5% or less difference)
        self.output_file = output_file                      # The file path for output
        self.output_format = output_format                  # Das Ausgabeformat (csv, html, json)
        self.show_time = show_time                          # Controls the display of comparison time
        self.show_table = show_table                        # Controls the display of results as a table
        self.show_id = show_id                              # Controls the display of the ID column
        self.hash_algorithm = hash_algorithm                # Controls the display of the hash value
        self.show_pixel_size = show_pixel_size              # Controls the display of pixel size
        self.show_file_size = show_file_size                # Controls the display of file size
        self.show_stats = show_stats                        # Controls the display of statistics
        self.hash_method = hash_method                      # Perceptual hash method (ahash, dhash or phash)
        self.recursive = recursive                          # Also search subdirectories in directory mode
        self.display_root = None                            # Set in recursive mode to show paths relative to the input directory
        self.max_hash_value = 64                            # All hash methods use an 8x8 hash, so the maximum Hamming distance is 64
        if self.similar:                                    # -s limits the allowed difference to 5% in every mode and output
            self.percent = min(self.percent, 5)
        self.phash_cache = {}                               # Perceptual hash per image path, so every image is only hashed once

    # Function to calculate the perceptual hash (cached per image)
    def calculate_phash(self, image_path):
        if image_path not in self.phash_cache:
            with Image.open(image_path) as img:             # Open image with Pillow
                self.phash_cache[image_path] = HASH_METHODS[self.hash_method](img)  # Calculate the hash with the selected method
        return self.phash_cache[image_path]

    # Name shown for an image: the file name, or the path below the input directory in recursive mode
    def display_name(self, image_path):
        if self.display_root:
            return os.path.relpath(image_path, self.display_root)
        return os.path.basename(image_path)

    # Function to compare hashes
    def compare_hashes(self, hash1, hash2):
        """Compare two perceptual hashes."""
        return hash1 - hash2                                # Calculate and return the difference between the hashes

    # Function to compare 2 images based on the perceptual hash 
    def compare_images(self, image1, image2):
        start_time = time.time()                                        # Start time for each pair    

        hash1 = self.calculate_phash(image1)                            # Calculate perceptual hash for image 1
        hash2 = self.calculate_phash(image2)                            # Calculate perceptual hash for image 2
        
        difference = self.compare_hashes(hash1, hash2)                  # Compare hashes
        difference_percent = (difference / self.max_hash_value) * 100   # Convert difference to percentage
        is_within_percent = difference_percent <= self.percent          # Check if the difference is within the allowed percentage

        end_time = time.time()                                          # End time for each pair
        comparison_time = end_time - start_time                         # Calculate comparison time from start and end time
        
        return (image1, image2, difference_percent, is_within_percent, comparison_time) # Return results: image 1, image 2, difference, percentage, comparison time

    # Hash a single image, returns the error instead of raising it if the file cannot be read
    def try_calculate_phash(self, image_path):
        try:
            self.calculate_phash(image_path)
            return None
        except Exception as error:  # Pillow raises various exception types for broken files
            return error

    # Hash all images in parallel and return the ones that could be read
    def hash_images(self, image_list):
        # Decoding and hashing the images is the expensive part, so it runs once per image in parallel
        with concurrent.futures.ThreadPoolExecutor() as executor:
            errors = list(executor.map(self.try_calculate_phash, image_list))

        readable_images = []
        for image_path, error in zip(image_list, errors):
            if error is None:
                readable_images.append(image_path)
            else:
                print(f"Skipping '{image_path}': {error}", file=sys.stderr)

        return readable_images

    # Hash all images, then compare every pair
    def compare_multiple_images(self, image_list):
        """Compare every image pair. Returns (pairs within the threshold, number of comparisons, wall-clock time)."""
        all_differences = []
        start_time = time.time()

        image_list = self.hash_images(image_list)  # Unreadable images are reported and left out
        image_pairs = [(image_list[i], image_list[j]) for i in range(len(image_list)) for j in range(i + 1, len(image_list))]

        # The pair comparisons only use the cached hashes
        for pair in image_pairs:
            image1, image2, difference_percent, is_within_percent, comparison_time = self.compare_images(pair[0], pair[1])
            if is_within_percent:  # Only keep pairs within the allowed difference
                all_differences.append({
                    "image1": image1,
                    "image2": image2,
                    "difference": difference_percent,
                    "comparison_time": comparison_time,
                })

        elapsed_time = time.time() - start_time

        all_differences.sort(key=lambda x: x['difference'])

        return all_differences, len(image_pairs), elapsed_time

    # Function to check if the file is a supported image format
    def is_supported_image(self, file_path):
        return any(file_path.lower().endswith(ext) for ext in SUPPORTED_FORMATS)                            # Check if the file extension is in the list of supported formats

    # Function to determine the file size
    def get_image_size(self, file_path):
        return human_readable_size(os.path.getsize(file_path))                                              # Convert file size to a human-readable format

    # Function to generate the table data
    def generate_table_data(self, all_differences):
        table_data = []                                                                                     # Create table for the data                    
        headers = []                                                                                        # Create header for the table    

        # Add column headers if --id is specified
        if self.show_id:
            headers.append("ID")

        headers.extend(["Image 1", "Image 2", "Difference (%)"])    # Add column headers 

        # Add file size if --file-size is specified (per image)
        if self.show_file_size:
            headers.append("Image 1 Size")
            headers.append("Image 2 Size")

        # Add pixel size if --pixel-size is specified (per image)
        if self.show_pixel_size:
            headers.append("Image 1 Dimensions")
            headers.append("Image 2 Dimensions")

        # Add hash values if --hash is specified (per image)
        if self.hash_algorithm:
            headers.append(f"Image 1 {self.hash_algorithm.upper()} Hash")
            headers.append(f"Image 2 {self.hash_algorithm.upper()} Hash")

        # Add comparison time if --time is specified
        if self.show_time:
            headers.append("Comparison Time")

        # Generate table data
        for index, diff in enumerate(all_differences, start=1):
            row = []

            # Add ID if --id is specified
            if self.show_id:
                row.append(index)

            # Add image names, extract filename, add difference in percentage (per image)
            image1_name = self.display_name(diff['image1'])
            image2_name = self.display_name(diff['image2'])
            
            row.extend([
                image1_name,
                image2_name,
                f"{diff['difference']:.2f}%"
            ])

            # Add file size if --file-size is specified (per image)
            if self.show_file_size:
                image1_size = self.get_image_size(diff['image1'])
                image2_size = self.get_image_size(diff['image2'])
                row.append(image1_size)
                row.append(image2_size)

            # Add pixel size if --pixel-size is specified (per image)
            if self.show_pixel_size:
                image1_dimensions = f"{get_image_dimensions(diff['image1'])[0]}x{get_image_dimensions(diff['image1'])[1]} px"
                image2_dimensions = f"{get_image_dimensions(diff['image2'])[0]}x{get_image_dimensions(diff['image2'])[1]} px"
                row.append(image1_dimensions)
                row.append(image2_dimensions)

            # Add hash values if --hash is specified (per image)
            if self.hash_algorithm:
                image1_hash = calculate_hash(diff['image1'], self.hash_algorithm)
                image2_hash = calculate_hash(diff['image2'], self.hash_algorithm)
                row.append(image1_hash)
                row.append(image2_hash)

            # Add calculation time if --time is specified (per image pair)
            if self.show_time:
                row.append(f"{diff['comparison_time']:.4f} seconds")

            table_data.append(row) # Add row to the table 

        return headers, table_data # Return header and table data

    # Print the differences to the console, as a text table if -t is used, otherwise as one line per pair
    def print_differences(self, all_differences):
        if not all_differences:
            print(f"No images found that match the specified deviation of {self.percent}%.")
            return

        # generate_table_data() defines the columns for every kind of output
        headers, table_data = self.generate_table_data(all_differences)

        if self.show_table:
            print(tabulate(table_data, headers=headers, tablefmt="grid"))
        else:
            # Plain output: "Column: value" for every column of the table
            labels = [header.replace(" (%)", "") for header in headers]
            for row in table_data:
                print(", ".join(f"{label}: {value}" for label, value in zip(labels, row)))

    # Generate an HTML report using the tabulate module
    def generate_html_report(self, all_differences):
        headers, table_data = self.generate_table_data(all_differences)

        if not table_data:
            print("No data available for HTML report.")
            return

        # Image sources are written relative to the location of the report
        report_directory = os.path.dirname(self.output_file) or '.'
        name_column = 1 if self.show_id else 0  # The ID column shifts the image columns by one

        # Replace the file names with image tags, built from the full paths of each pair
        for row, diff in zip(table_data, all_differences):
            for offset, key in enumerate(('image1', 'image2')):
                relative_path = os.path.relpath(diff[key], report_directory).replace(os.sep, '/')
                src = html.escape(urllib.parse.quote(relative_path), quote=True)
                name = html.escape(self.display_name(diff[key]))
                row[name_column + offset] = f"<img src='{src}' alt='Image {offset + 1}' style='max-width: 200px; border-radius: 8px;'><br><small>{name}</small>"

        html_content = f"""<!DOCTYPE html>
        <html>
        <head>
            <meta charset="utf-8">
            <title>Image Comparison Report</title>
            <style>
                body {{ font-family: Arial, sans-serif; background-color: #f4f4f4; color: #333; font-size: 10px; }}
                table {{ width: 100%; border-collapse: collapse; }}
                th, td {{ padding: 10px; border: 1px solid #ddd; text-align: center; }}
                th {{ background-color: #4CAF50; color: white; }}
                img {{ border-radius: 15px; box-shadow: 0 4px 8px rgba(0, 0, 0, 0.1); }}
                small {{ display: block; margin-top: 5px; font-size: 10px; color: #555; }}  /* Style for image captions */
                p {{ margin-top: 5px; font-size: 10px; color: #555; }}
                h1 {{ font-size: 20px; }}  /* Set font size for the heading */
            </style>
        </head>
        <body>
            <h1>Image Comparison Report</h1>
            {tabulate(table_data, headers=headers, tablefmt="unsafehtml")}
        </body>
        </html>
        """

        with open(self.output_file, 'w', encoding='utf-8') as f:
            f.write(html_content)

        print(f"HTML report generated: {self.output_file}")

    # Function to generate a CSV report
    def generate_csv_report(self, all_differences):
        headers, table_data = self.generate_table_data(all_differences)

        # Write the CSV file
        with open(self.output_file, 'w', newline='', encoding='utf-8') as csvfile:
            csv_writer = csv.writer(csvfile)
            csv_writer.writerow(headers)  
            csv_writer.writerows(table_data)

        print(f"CSV report generated: {self.output_file}")

    # Function to generate a JSON report
    def generate_json_report(self, all_differences):
        """Generate a JSON report."""
        headers, table_data = self.generate_table_data(all_differences)
        json_data = [dict(zip(headers, row)) for row in table_data] 

        # Write the JSON file
        with open(self.output_file, 'w', encoding='utf-8') as jsonfile:
            json.dump(json_data, jsonfile, indent=4)

        print(f"JSON report generated: {self.output_file}")

    # Function to output statistics about the comparisons
    def print_stats(self, total_comparison_time, num_comparisons):
        """Print statistics about the comparisons."""
        if num_comparisons > 0:
            avg_time = total_comparison_time / num_comparisons
            print(f"\n--- Statistics ---")
            print(f"Total time for comparing all images: {total_comparison_time:.4f} seconds")
            print(f"Average time per comparison: {avg_time:.6f} seconds")
            print(f"Total number of comparisons: {num_comparisons}")
        else:
            print("\nNo comparisons made.")

    # Write the report in the selected output format, if one was requested
    def write_report(self, all_differences):
        if not self.output_file:
            return
        if self.output_format == 'html':
            self.generate_html_report(all_differences)
        elif self.output_format == 'csv':
            self.generate_csv_report(all_differences)
        elif self.output_format == 'json':
            self.generate_json_report(all_differences)

    # Process the inputs and run the image comparisons, returns the exit code (0 = success, 1 = error)
    def process(self):
        total_comparison_time = 0.0  # Wall-clock time of all comparisons
        num_comparisons = 0          # Number of comparisons performed

        if len(self.input_paths) == 1:

            # Directory mode
            directory = self.input_paths[0]
            if not os.path.isdir(directory):
                print(f"The directory '{directory}' does not exist.")
                return 1

            if self.recursive:
                # Walk through all subdirectories, hidden directories are left out
                self.display_root = directory
                image_list = []
                for current_directory, subdirectories, files in os.walk(directory):
                    subdirectories[:] = sorted(d for d in subdirectories if not d.startswith('.'))
                    image_list.extend(os.path.join(current_directory, f) for f in sorted(files) if self.is_supported_image(f))
            else:
                image_list = [os.path.join(directory, f) for f in os.listdir(directory) if os.path.isfile(os.path.join(directory, f)) and self.is_supported_image(f)]

            if not image_list:
                print(f"No supported image files found in directory '{directory}'.")
                return 1

            if len(image_list) < 2:
                print(f"At least two supported image files are required, but only one was found in directory '{directory}'.")
                return 1

            all_differences, num_comparisons, total_comparison_time = self.compare_multiple_images(image_list)

            if num_comparisons == 0:
                print(f"Fewer than two readable image files found in directory '{directory}'.")
                return 1

            self.print_differences(all_differences)
            self.write_report(all_differences)

        elif len(self.input_paths) == 2:

            # Two-image mode
            image1, image2 = self.input_paths

            if not (self.is_supported_image(image1) and self.is_supported_image(image2)):
                print(f"One or both of the specified files are not supported image files.")
                return 1

            for image in (image1, image2):
                if not os.path.isfile(image):
                    print(f"The file '{image}' does not exist.")
                    return 1

            try:
                image1, image2, difference_percent, is_within_percent, comparison_time = self.compare_images(image1, image2)
            except Exception as error:  # Pillow raises various exception types for broken files
                print(f"The images could not be compared: {error}")
                return 1

            total_comparison_time = comparison_time
            num_comparisons = 1

            if is_within_percent:
                output = f"'{image1}' and '{image2}' are within the specified deviation (Difference: {difference_percent:.2f}%)"
            else:
                output = f"'{image1}' and '{image2}' are different (Difference: {difference_percent:.2f}%, allowed: {self.percent}%)"
            if self.show_time:
                output += f", Comparison time: {comparison_time:.4f} seconds"
            print(output)

            pair = [{
                "image1": image1,
                "image2": image2,
                "difference": difference_percent,
                "comparison_time": comparison_time,
            }]

            # Show the pair in the same layout as in directory mode if any detail option is set
            if self.show_table or self.show_id or self.hash_algorithm or self.show_pixel_size or self.show_file_size:
                self.print_differences(pair)

            # Like in directory mode, only pairs within the threshold end up in the report
            if is_within_percent:
                self.write_report(pair)

        else:
            print("Please specify either a directory or exactly two image files.")
            return 1

        # Print statistics if --stats is used
        if self.show_stats:
            self.print_stats(total_comparison_time, num_comparisons)

        return 0

# Main function to run the script
def main():
    # Process parameters and arguments
    parser = argparse.ArgumentParser(description="Compare images in a directory or two specific image files using hashes.")
    parser.add_argument('-i', '--input', type=str, nargs='+', required=True, help='Path to a directory or to two image files')
    parser.add_argument('-p', '--percent', type=int, default=100, help='Maximum difference in percent for an image pair to be reported (e.g., -p 10 reports pairs that differ by at most 10%%; default: 100 = report all pairs)')
    parser.add_argument('-s', '--similar', action='store_true', help='Only report images with up to 5%% difference (same as -p 5)')
    parser.add_argument('-o', '--output', type=str, nargs=2, help='Output format and file, e.g., "-o html output.html" or "-o csv output.csv" or "-o json output.json"')
    parser.add_argument('-T', '--time', action='store_true', help='Display comparison time for each image pair')
    parser.add_argument('-t', '--table', action='store_true', help='Display comparison results as a text table')
    parser.add_argument('-N', '--id', action='store_true', help='Add an ID column with a running number')
    parser.add_argument('-H', '--hash', type=str, help='Display hash for the specified algorithm (e.g., sha256, md5, etc.)')
    parser.add_argument('-P', '--pixel-size', action='store_true', help='Display image dimensions in pixels (width x height) in the table')
    parser.add_argument('-F', '--file-size', action='store_true', help='Display file size of images in the table')
    parser.add_argument('-r', '--recursive', action='store_true', help='Also compare the images in all subdirectories of the given directory')
    parser.add_argument('-m', '--method', type=str, choices=sorted(HASH_METHODS), default='ahash', help='Perceptual hash method: ahash (average hash, default), dhash (difference hash) or phash (DCT based hash)')
    parser.add_argument('-S', '--stats', action='store_true', help='Display statistics: total time, average time per comparison, and number of comparisons')
    args = parser.parse_args()

    # Only a single directory or exactly two image files are valid inputs
    if len(args.input) > 2:
        parser.error("specify either a directory or exactly two image files")

    if not 0 <= args.percent <= 100:
        parser.error("--percent must be between 0 and 100")

    # Check if the specified hash algorithm is available, if --hash is used
    if args.hash and args.hash not in hashlib.algorithms_available:
        print(f"Error: The specified hash algorithm '{args.hash}' is not available in hashlib.")
        return 1

    # Check if the specified output format is supported
    output_format = None
    output_file = None
    if args.output:
        output_format, output_file = args.output
        if output_format not in ['html', 'csv', 'json']:
            print(f"Error: Unsupported output format '{output_format}'. Supported formats are 'html', 'csv', and 'json'.")
            return 1

    # Create ImageComparator object and start the comparison process
    comparator = ImageComparator(
        input_paths=args.input,             # Paths to the input images
        percent=args.percent,               # Percentage of maximum deviation
        similar=args.similar,               # Filters similar images (5% or less difference)
        output_file=output_file,            # File path for output
        output_format=output_format,        # Output format (csv, html, json)
        show_time=args.time,                # Controls the display of comparison time
        show_table=args.table,              # Controls the display of results as a table
        show_id=args.id,                    # Controls the display of the ID column
        hash_algorithm=args.hash,           # Controls the display of the hash value
        show_pixel_size=args.pixel_size,    # Controls the display of pixel size
        show_file_size=args.file_size,      # Controls the display of file size
        show_stats=args.stats,              # Controls the display of statistics
        hash_method=args.method,            # Perceptual hash method
        recursive=args.recursive            # Also search subdirectories
    )
    return comparator.process()

if __name__ == "__main__":
    sys.exit(main())
