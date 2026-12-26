import uncompyle6
import os
import shutil
import zipfile
import logging
import struct
import traceback
import decompyle3
import multiprocessing
from concurrent.futures import ProcessPoolExecutor, as_completed
from tkinter import Tk, Label, Button, filedialog, messagebox, Frame, Text, StringVar, BooleanVar, Checkbutton, Entry, LabelFrame, ttk
from tkinter.font import Font
from datetime import datetime
from io import StringIO
from tqdm import tqdm
import naming
import ai_naming


# Set up logging for errors
logging.basicConfig(filename='decompilation_errors.log', level=logging.ERROR)


def get_pyc_info(file_path):
    """Extracts the magic number and timestamp from the .pyc file."""
    with open(file_path, 'rb') as f:
        magic = f.read(4)
        # Get the current date and time with milliseconds
        current_datetime = datetime.now()
        timestamp = current_datetime.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    return magic, timestamp

def write_decompiled_output(decompiled_file_path, source, convention=None):
    """Zapisuje zdekompilowany kod, opcjonalnie normalizując nazwy definicji."""
    if convention in naming.CONVENTIONS:
        try:
            # Nieobfuskowane pliki zostawiamy bez zmian (bez snake_case i bez placeholderow).
            source = naming.rename_source_auto(source, convention)
        except Exception as e:
            error_message = f"Failed to rename definitions in {decompiled_file_path}: {str(e)}"
            logging.error(error_message)
            logging.error(traceback.format_exc())
            print(error_message)
    try:
        # Obfuscated modules may contain non-ASCII identifiers (e.g. Arabic names in MCCC).
        source = naming.replace_non_ascii_identifiers(source)
    except Exception as e:
        error_message = f"Failed to replace non-ASCII identifiers in {decompiled_file_path}: {str(e)}"
        logging.error(error_message)
        logging.error(traceback.format_exc())
    with open(decompiled_file_path, 'w', encoding='utf-8') as f:
        f.write(source)


def decompile_pyc(file_info, temp_dir, output_dir, convention=None):
    root, file = file_info
    bytecode_file = os.path.join(root, file)

    # Create the corresponding directory in the output folder
    relative_path = os.path.relpath(root, temp_dir)
    target_dir = os.path.join(output_dir, relative_path)
    os.makedirs(target_dir, exist_ok=True)

    # Output file path for the decompiled Python file (removes .pyc extension)
    decompiled_file_path = os.path.join(target_dir, f'{file[:-4]}.py')

    try:
        string_io = StringIO()
        uncompyle6.decompile_file(bytecode_file, string_io)
        write_decompiled_output(decompiled_file_path, string_io.getvalue(), convention)
        return f"{decompiled_file_path} decompiled successfully."
    except Exception as e:
        # uncompyle6 may fail with SourceWalkerError, ParserError and others on real mods;
        # any failure should fall back to decompyle3 instead of crashing the whole run.
        error_message = f"Failed to decompile with uncompyle6 {bytecode_file}: {str(e)}"
        logging.error(error_message)  # Log the error to the file
        print(error_message)

        # Get and log .pyc file info
        magic, timestamp = get_pyc_info(bytecode_file)
        logging.error(f"Magic: {magic}, Timestamp: {timestamp}")

        # Attempt decompilation with decompyle3
        try:
            string_io = StringIO()
            decompyle3.decompile_file(bytecode_file, string_io)
            write_decompiled_output(decompiled_file_path, string_io.getvalue(), convention)
            logging.error(f"{decompiled_file_path} decompiled successfully with decompyle3.")
            # Get and log .pyc file info
            magic, timestamp = get_pyc_info(bytecode_file)
            logging.error(f"Magic: {magic}, Timestamp: {timestamp}")
            return f"{decompiled_file_path} decompiled successfully with decompyle3."

        except Exception as e:
            decompile_error_message = f"Also failed with decompyle3: {str(e)}"
            logging.error(decompile_error_message)
            logging.error(traceback.format_exc())
            print(decompile_error_message)
            return decompile_error_message

def copy_files(file_info, temp_dir, output_dir):
    root, file = file_info
    bytecode_file = os.path.join(root, file)

    # Create the corresponding directory in the output folder
    relative_path = os.path.relpath(root, temp_dir)
    target_dir = os.path.join(output_dir, relative_path)
    os.makedirs(target_dir, exist_ok=True)

    # Output file path in the target directory (keeps .pyc extension)
    target_file_path = os.path.join(target_dir, file)

    try:
        # Copy the file from temp_dir to output_dir
        shutil.copy(bytecode_file, target_file_path)
        return f"{target_file_path} copied successfully."
    except Exception as e:
        error_message = f"Failed to copy {bytecode_file}: {str(e)}"
        logging.error(error_message)  # Log the error to the file
        print(error_message)
        return error_message

def set_progress(total, done):
    """Aktualizuje pasek postępu GUI (Canvas tworzony w sekcji __main__)."""
    try:
        width = progress_bar.winfo_width()
        if width <= 1:
            root.update_idletasks()
            width = progress_bar.winfo_width()
        fraction = min(max(int(done) / max(int(total), 1), 0.0), 1.0)
        progress_bar.coords(progress_rect, 2, 2, max(2, int(width * fraction) - 2), progress_bar.winfo_height() - 2)
    except Exception:
        pass


# Function to run the decompilation process
def start_decompiling():
    print("start")
    input_path = input_file.get()
    print(input_file.get())
    if not input_path or not input_path.endswith('.ts4script'):
        messagebox.showerror("Error", "Please select a valid .ts4script file")
        return

    output_dir = './modfile_decompiled/'
    temp_dir = './temp_extract/'
    convention = NAMING_OPTIONS[naming_combo.current()][1]
    set_progress(1, 0)

    # Make sure the output directory exists
    os.makedirs(output_dir, exist_ok=True)


    console_text.insert('1.0', 'Unzip ts4script \n')
    root.update()


    # Step 1: Unzip the .ts4script file into a temporary directory
    with zipfile.ZipFile(input_path, 'r') as zip_ref:
        zip_ref.extractall(temp_dir)

    print("extracted")
    console_text.insert('1.0', 'Gather files \n')
    root.update()

    # Step 2: Get a list of all files to process
    all_pyc_files = []
    another_files = []
    for roots, dirs, files in os.walk(temp_dir):
        for file in files:
            if file.endswith('.pyc'):
                all_pyc_files.append((roots, file))
            else:
                another_files.append((roots, file))
    
    console_text.insert('1.0', 'Decompile files \n')
    root.update()

    print("init multicore")

    # Step 3: Use ProcessPoolExecutor to decompile in parallel
    with ProcessPoolExecutor() as executor:
        futures = {
            executor.submit(decompile_pyc, file_info, temp_dir, output_dir, convention): file_info
            for file_info in all_pyc_files
        }

        # Postęp wagowy rozmiarem plików (nie liczbą): duży plik rusza pasek bardziej niż mały.
        file_sizes = {}
        for info in futures.values():
            path = os.path.join(info[0], info[1])
            try:
                file_sizes[info] = os.path.getsize(path)
            except OSError:
                file_sizes[info] = 0
        total_bytes = sum(file_sizes.values()) or 1
        done_bytes = 0
        set_progress(total_bytes, 0)
        for done_count, future in enumerate(tqdm(as_completed(futures), total=len(futures), desc="Decompiling files", unit="file"), 1):
            done_bytes += file_sizes.get(futures[future], 0)
            set_progress(total_bytes, done_bytes)
            progress_label.config(text=f"Decompiling: {done_count}/{len(futures)}")
            try:
                result = future.result()
            except Exception as e:
                # One broken .pyc must not stop the whole mod from being processed
                result = f"Decompilation failed: {e}"
                logging.error(result)
                logging.error(traceback.format_exc())
            console_text.insert('1.0', f"[Decompile {done_count}/{len(futures)}] " + result + " \n")
            root.update()
    
    console_text.insert('1.0', 'Copy not .pyc files \n')
    root.update()

    # Step 3.5: Use ProcessPoolExecutor to copy in parallel
    with ProcessPoolExecutor() as executor:
        futures = {
            executor.submit(copy_files, file_info, temp_dir, output_dir): file_info
            for file_info in another_files
        }

        copy_sizes = {}
        for info in futures.values():
            path = os.path.join(info[0], info[1])
            try:
                copy_sizes[info] = os.path.getsize(path)
            except OSError:
                copy_sizes[info] = 0
        copy_total = sum(copy_sizes.values()) or 1
        copy_done = 0
        set_progress(copy_total, 0)
        for done_count, future in enumerate(tqdm(as_completed(futures), total=len(futures), desc="Copy files", unit="file"), 1):
            copy_done += copy_sizes.get(futures[future], 0)
            set_progress(copy_total, copy_done)
            result = future.result()
            console_text.insert('1.0', f"[Copy {done_count}/{len(futures)}] " + result + " \n")
            root.update()
    
    # Step 3.6: Optional AI naming of functions, methods and classes with local Ollama
    ai_summary = ""
    if ai_naming_var.get():
        ai_url = ai_url_var.get().strip() or ai_naming.DEFAULT_URL
        ai_model = ai_model_var.get().strip() or ai_naming.DEFAULT_MODEL
        ai_targets = []
        for pyc_root, pyc_file in all_pyc_files:
            output_py = os.path.join(output_dir, os.path.relpath(pyc_root, temp_dir), f'{pyc_file[:-4]}.py')
            if os.path.exists(output_py):
                ai_targets.append(output_py)
        ai_total = len(ai_targets)
        ai_changed = 0
        ai_skipped = 0
        ai_failed = 0
        progress_label.config(text=f"AI naming (Ollama: {ai_model}): 0/{ai_total}")
        set_progress(ai_total, 0)
        console_text.insert('1.0', f'AI naming (Ollama: {ai_model}): {ai_total} plików \n')
        root.update()
        for ai_index, output_py in enumerate(ai_targets, 1):
            prefix = f"[AI {ai_index}/{ai_total}] "
            # Pasek per plik: w obrębie bieżącego pliku (po chunkach dla dużych plików).
            def ai_progress(done_chunks, total_chunks, _index=ai_index, _path=output_py):
                set_progress(total_chunks, done_chunks)
                progress_label.config(
                    text=f"AI {ai_index}/{ai_total}: {os.path.basename(_path)} (fragment {done_chunks}/{total_chunks})")
                root.update()

            progress_label.config(text=f"AI naming (Ollama: {ai_model}): {ai_index}/{ai_total}")
            try:
                with open(output_py, 'r', encoding='utf-8') as f:
                    source = f.read()
                if not naming.is_obfuscated(source):
                    ai_skipped += 1
                    set_progress(1, 1)
                    console_text.insert('1.0', prefix + f"AI pominięte (nieobfuskowany plik): {output_py} \n")
                    root.update()
                    continue
                new_source, ai_mapping = ai_naming.rename_source_with_ai(
                    source, url=ai_url, model=ai_model, progress=ai_progress)
                if ai_mapping:
                    with open(output_py, 'w', encoding='utf-8') as f:
                        f.write(new_source)
                    ai_changed += 1
                    ai_message = prefix + f"AI names: {output_py} ({len(ai_mapping)}): " + ", ".join(
                        f"{old} -> {new}" for old, new in sorted(ai_mapping.items()))
                else:
                    ai_message = prefix + f"AI names: {output_py} (bez zmian)"
            except ai_naming.AiNamingError as e:
                if "błąd składni" in str(e):
                    ai_skipped += 1
                    ai_message = prefix + f"AI pominięte (uszkodzony plik): {output_py}"
                else:
                    ai_failed += 1
                    ai_message = prefix + f"AI naming failed for {output_py}: {e}"
                    logging.error(ai_message)
            except Exception as e:
                ai_failed += 1
                ai_message = prefix + f"AI naming failed for {output_py}: {e}"
                logging.error(ai_message)
                logging.error(traceback.format_exc())
            console_text.insert('1.0', ai_message + " \n")
            root.update()
        ai_summary = f"AI: {ai_total} plików, zmienione: {ai_changed}, pominięte: {ai_skipped}, błędy: {ai_failed}"
        console_text.insert('1.0', ai_summary + " \n")
        progress_label.config(text=ai_summary)
        root.update()

    # Step 4: Clean up the temporary directory  
    console_text.insert('1.0',"cleaning \n")
    root.update()
    print("cleaning")
    shutil.rmtree(temp_dir)
    print("cleaned")
    console_text.insert('1.0',"cleaned \n")
    root.update()

    
    final_text = f"Decompiled files saved to {output_dir}"
    if ai_summary:
        final_text += f" | {ai_summary}"
    try:
        set_progress(1, 1)
    except Exception:
        pass
    progress_label.config(text=final_text)
    messagebox.showinfo("Complete", f"Decompiled files saved to {output_dir}")


# Function to select the input .ts4script file
def select_file():
    file_path = filedialog.askopenfilename(filetypes=[("TS4 Script", "*.ts4script")])
    if file_path:
        input_file.set(file_path)
        print(file_path)
        # config() returns None, so the label must not be chained with .pack(); it is already packed.
        Selected_file.config(text=f"Selected: {file_path}")


if __name__ == '__main__':
    multiprocessing.freeze_support()  # For Windows, prevents the script from being re-executed in subprocesses


    # Create the tkinter GUI
    root = Tk()
    root.resizable(width=False, height=False)
    root.title("TS4Script Decompiler")

    text_font = Font(family="Helvetica", size=15)


    # Variable to store the selected file path
    input_file = StringVar()

    # Create and place the label and buttons
    Label(root, text="Select .ts4script file:",font=text_font).pack(pady=10)

    select_button = Button(root, text="Browse", command=select_file,font=text_font,padx=10)
    select_button.pack()

    Selected_file = Label(root, text="Selected:",font=text_font,padx=10)
    Selected_file.pack()

    # Naming convention for functions, methods and classes in decompiled code
    NAMING_OPTIONS = (
        ("Bez zmian", None),
        ("snake_case (PEP 8)", naming.SNAKE_CASE),
        ("camelCase", naming.CAMEL_CASE),
    )
    naming_label = Label(root, text="Naming convention:",font=text_font)
    naming_label.pack(pady=(10, 0))
    naming_combo = ttk.Combobox(root, state="readonly", font=text_font,
                                values=[label for label, _ in NAMING_OPTIONS])
    naming_combo.current(1)
    naming_combo.pack()

    # Optional AI naming through a local Ollama instance
    ai_frame = LabelFrame(root, text="AI naming (Ollama)", font=text_font)
    ai_frame.pack(fill="x", padx=10, pady=(12, 0))
    ai_naming_var = BooleanVar(value=ai_naming.is_available(ai_naming.DEFAULT_URL, timeout=1))
    ai_check = Checkbutton(ai_frame, text="Nazywaj funkcje/metody/klasy przez AI", variable=ai_naming_var, font=text_font)
    ai_check.pack(anchor="w")
    ai_url_row = Frame(ai_frame)
    ai_url_row.pack(fill="x")
    Label(ai_url_row, text="URL:", font=text_font).pack(side="left")
    ai_url_var = StringVar(value=ai_naming.DEFAULT_URL)
    Entry(ai_url_row, textvariable=ai_url_var, font=text_font).pack(side="left", fill="x", expand=True)
    ai_model_row = Frame(ai_frame)
    ai_model_row.pack(fill="x")
    Label(ai_model_row, text="Model:", font=text_font).pack(side="left")
    ai_model_var = StringVar(value=ai_naming.DEFAULT_MODEL)
    Entry(ai_model_row, textvariable=ai_model_var, font=text_font).pack(side="left", fill="x", expand=True)

    start_row = Frame(root)
    start_row.pack(fill="x", padx=10, pady=20)
    decompile_button = Button(start_row, text="Start Decompiling", command=start_decompiling,font=text_font)
    decompile_button.pack(side="left", padx=(0, 10))
    from tkinter import Canvas
    progress_bar = Canvas(start_row, height=34, bg="#e8e8e8", relief="sunken", borderwidth=1, highlightthickness=0)
    progress_bar.pack(side="left", fill="x", expand=True)
    progress_rect = progress_bar.create_rectangle(2, 2, 2, 32, fill="#4da3ff", outline="")

    progress_label = Label(root, text="",font=text_font)
    progress_label.pack()

        # Add a button to toggle console output
    Label(root, text="Output:").pack(side="top", anchor="nw")

    # Console output frame (hidden by default)
    console_frame = Frame(root)
    console_frame.pack()

    console_text = Text(console_frame, height=10,borderwidth=2, wrap="word",font=text_font)
    console_text.pack(side="left", fill="both", expand=True,padx=10, pady=10)

    # Start the GUI event loop
    root.mainloop()
