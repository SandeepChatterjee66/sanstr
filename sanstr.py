#!/usr/bin/env python3
"""
sanstr - A powerful string manipulation language and utility
Author: Claude (Anthropic)
Version: 1.0.0

A cross-platform command-line tool for advanced string manipulation,
templating, and file operations.
"""

import os
import sys
import re
import shutil
import argparse
import configparser
import subprocess
import tempfile
from pathlib import Path
from datetime import datetime, timedelta
from typing import Dict, List, Any, Optional, Union, Tuple
import glob


class SanstrError(Exception):
    """Custom exception for sanstr-specific errors"""
    pass


class ConfigManager:
    """Manages sanstr configuration and template storage"""
    
    def __init__(self):
        self.home_dir = Path.home()
        self.config_dir = self.home_dir / '.sanstr'
        self.config_file = self.home_dir / '.sanstrrc'
        self.template_dir = self.config_dir / 'templates'
        self._ensure_config_exists()
    
    def _ensure_config_exists(self):
        """Create configuration directories if they don't exist"""
        self.config_dir.mkdir(exist_ok=True)
        self.template_dir.mkdir(exist_ok=True)
        
        if not self.config_file.exists():
            self._create_default_config()
    
    def _create_default_config(self):
        """Create default configuration file"""
        config = configparser.ConfigParser()
        config['DEFAULT'] = {
            'template_dir': str(self.template_dir),
            'default_editor': 'nano' if shutil.which('nano') else 'vim'
        }
        
        with open(self.config_file, 'w') as f:
            config.write(f)
    
    def get_template_dir(self) -> Path:
        """Get the template directory path"""
        return self.template_dir
    
    def get_editor(self) -> str:
        """Get the default editor"""
        config = configparser.ConfigParser()
        config.read(self.config_file)
        return config.get('DEFAULT', 'default_editor', fallback='nano')


class VariableParser:
    """Parses and manages declaration files"""
    
    def __init__(self, declaration_path: str):
        self.variables: Dict[str, Any] = {}
        self.declaration_path = Path(declaration_path)
        self._parse_declarations()
    
    def _parse_declarations(self):
        """Parse declaration files or directories"""
        if self.declaration_path.is_file():
            self._parse_file(self.declaration_path)
        elif self.declaration_path.is_dir():
            for file_path in self.declaration_path.rglob('*'):
                if file_path.is_file():
                    self._parse_file(file_path)
        else:
            raise SanstrError(f"Declaration path not found: {self.declaration_path}")
    
    def _parse_file(self, file_path: Path):
        """Parse a single declaration file"""
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                content = f.read()
            
            # Parse variable declarations
            lines = content.split('\n')
            i = 0
            while i < len(lines):
                line = lines[i].strip()
                
                # Skip comments and empty lines
                if not line or line.startswith('#'):
                    i += 1
                    continue
                
                # Check for variable assignment
                if '=' in line:
                    var_name, value_part = line.split('=', 1)
                    var_name = var_name.strip()
                    value_part = value_part.strip()
                    
                    # Handle multi-line strings
                    if value_part.startswith("''''"):
                        value_lines = []
                        i += 1
                        while i < len(lines) and not lines[i].strip().endswith("'''"):
                            value_lines.append(lines[i])
                            i += 1
                        if i < len(lines):
                            last_line = lines[i].strip()
                            if last_line.endswith("'''"):
                                value_lines.append(last_line[:-3])
                        self.variables[var_name] = '\n'.join(value_lines)
                    
                    # Handle single-line strings with triple quotes
                    elif value_part.startswith("'''") and value_part.endswith("'''"):
                        self.variables[var_name] = value_part[3:-3].strip()
                    
                    # Handle quoted strings
                    elif value_part.startswith('"') and value_part.endswith('"'):
                        self.variables[var_name] = value_part[1:-1]
                    
                    # Handle ranges
                    elif '...' in value_part:
                        self.variables[var_name] = self._parse_range(value_part)
                    
                    # Handle numbers
                    elif value_part.isdigit() or (value_part.startswith('-') and value_part[1:].isdigit()):
                        self.variables[var_name] = int(value_part)
                    
                    # Handle floats
                    elif self._is_float(value_part):
                        self.variables[var_name] = float(value_part)
                    
                    # Default to string
                    else:
                        self.variables[var_name] = value_part
                
                i += 1
                
        except Exception as e:
            raise SanstrError(f"Error parsing declaration file {file_path}: {e}")
    
    def _is_float(self, value: str) -> bool:
        """Check if a string represents a float"""
        try:
            float(value)
            return '.' in value
        except ValueError:
            return False
    
    def _parse_range(self, range_str: str) -> List[Union[int, str]]:
        """Parse a range string like '1...10' or 'a...z'"""
        start, end = range_str.split('...', 1)
        start, end = start.strip(), end.strip()
        
        # Handle integer ranges
        if start.isdigit() and end.isdigit():
            return list(range(int(start), int(end) + 1))
        
        # Handle zero-padded integer ranges
        elif start.replace('0', '').isdigit() and end.replace('0', '').isdigit():
            start_int = int(start)
            end_int = int(end)
            pad_length = len(start)
            return [str(i).zfill(pad_length) for i in range(start_int, end_int + 1)]
        
        # Handle character ranges
        elif len(start) == 1 and len(end) == 1:
            return [chr(i) for i in range(ord(start), ord(end) + 1)]
        
        # Handle date ranges
        elif self._is_date(start) and self._is_date(end):
            return self._generate_date_range(start, end)
        
        else:
            raise SanstrError(f"Invalid range format: {range_str}")
    
    def _is_date(self, date_str: str) -> bool:
        """Check if a string is a valid date in YYYY-MM-DD format"""
        try:
            datetime.strptime(date_str, '%Y-%m-%d')
            return True
        except ValueError:
            return False
    
    def _generate_date_range(self, start_date: str, end_date: str) -> List[str]:
        """Generate a list of dates between start and end"""
        start = datetime.strptime(start_date, '%Y-%m-%d')
        end = datetime.strptime(end_date, '%Y-%m-%d')
        dates = []
        current = start
        while current <= end:
            dates.append(current.strftime('%Y-%m-%d'))
            current += timedelta(days=1)
        return dates
    
    def get_variable(self, name: str) -> Any:
        """Get a variable value"""
        return self.variables.get(name)
    
    def get_all_variables(self) -> Dict[str, Any]:
        """Get all variables"""
        return self.variables.copy()


class StringManipulator:
    """Handles string manipulation functions"""
    
    @staticmethod
    def lower(text: str) -> str:
        return text.lower()
    
    @staticmethod
    def upper(text: str) -> str:
        return text.upper()
    
    @staticmethod
    def title(text: str) -> str:
        return text.title()
    
    @staticmethod
    def camel(text: str) -> str:
        """Convert to camelCase"""
        # Handle snake_case, kebab-case, and space-separated
        words = re.split(r'[_\-\s]+', text.strip())
        if not words:
            return text
        return words[0].lower() + ''.join(word.capitalize() for word in words[1:])
    
    @staticmethod
    def snake(text: str) -> str:
        """Convert to snake_case"""
        # Handle camelCase first
        s1 = re.sub('(.)([A-Z][a-z]+)', r'\1_\2', text)
        # Handle remaining cases
        s2 = re.sub('([a-z0-9])([A-Z])', r'\1_\2', s1)
        # Replace spaces and hyphens with underscores
        s3 = re.sub(r'[\s\-]+', '_', s2)
        return s3.lower()
    
    @staticmethod
    def length(obj: Union[str, List]) -> int:
        return len(obj)
    
    @staticmethod
    def slice_obj(obj: Union[str, List], start: int, end: Optional[int] = None) -> Union[str, List]:
        if end is None:
            return obj[start:]
        return obj[start:end]
    
    @staticmethod
    def regex(text: str, pattern: str) -> str:
        """Extract using regex pattern"""
        match = re.search(pattern, text)
        return match.group(1) if match and match.groups() else (match.group(0) if match else "")


class TemplateProcessor:
    """Processes sanstr templates"""
    
    def __init__(self, variables: Dict[str, Any]):
        self.variables = variables.copy()
        self.manipulator = StringManipulator()
        
        # Add special variables
        self.variables['TODAY'] = datetime.now().strftime('%Y-%m-%d')
        self.variables['NOW'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        self.variables['PWD'] = str(Path.cwd())
        
        # Add environment variables
        for key, value in os.environ.items():
            self.variables[f'ENV.{key}'] = value
    
    def process_template(self, template_content: str) -> str:
        """Process a template and return the result"""
        # First, handle escape sequences in a way that preserves them for final rendering
        template_content = template_content.replace('\\{{', '__ESCAPED_OPEN__')
        template_content = template_content.replace('\\$$', '__ESCAPED_DOLLAR__')
        template_content = template_content.replace('\\[[', '__ESCAPED_BRACKET__')
        template_content = template_content.replace('\\->', '__ESCAPED_ARROW__')
        template_content = template_content.replace('\\|', '__ESCAPED_PIPE__')
        
        # Process template blocks
        result = self._process_blocks(template_content)
        
        # Restore escaped sequences as literals
        result = result.replace('__ESCAPED_OPEN__', '{{')
        result = result.replace('__ESCAPED_DOLLAR__', '$$')
        result = result.replace('__ESCAPED_BRACKET__', '[[')
        result = result.replace('__ESCAPED_ARROW__', '->')
        result = result.replace('__ESCAPED_PIPE__', '|')
        
        return result
    
    def _process_blocks(self, content: str) -> str:
        """Process template blocks {{ }}"""
        block_pattern = r'\{\{(.*?)\}\}([^\{\n]*)'
        
        def replace_block(match):
            block_content = match.group(1).strip()
            separator = match.group(2) if match.group(2) else '\n'
            
            # Handle separator escape sequences
            separator = separator.replace('\\n', '\n').replace('\\t', '\t').replace('\\f', '\f')
            
            return self._process_block_content(block_content, separator)
        
        return re.sub(block_pattern, replace_block, content)
    
    def _process_block_content(self, block_content: str, separator: str) -> str:
        """Process the content inside a template block"""
        # Handle conditional statements
        if block_content.strip().startswith('IF '):
            return self._process_conditional(block_content, separator)
        
        # Handle variable references and operations
        return self._process_variables(block_content, separator)
    
    def _process_conditional(self, block_content: str, separator: str) -> str:
        """Process IF/ELSE/ENDIF conditionals"""
        # Simple regex to match IF...ENDIF blocks
        if_pattern = r'IF\s+(.+?)(?:\s+ELSE\s+(.+?))?(?:\s+ENDIF)?'
        match = re.match(if_pattern, block_content.strip())
        
        if match:
            condition = match.group(1).strip()
            then_content = match.group(2).strip() if match.group(2) else ""
            else_content = ""
            
            # Extract ELSE content if present
            if ' ELSE ' in block_content:
                parts = block_content.split(' ELSE ', 1)
                condition = parts[0].replace('IF ', '', 1).strip()
                then_else = parts[1].strip()
                if ' ENDIF' in then_else:
                    then_else_parts = then_else.split(' ENDIF', 1)
                    then_content = then_else_parts[0].strip()
                else:
                    then_content = then_else
            
            # Evaluate condition
            if self._evaluate_condition(condition):
                return self._process_variables(then_content, separator)
            else:
                return self._process_variables(else_content, separator) if else_content else ""
        
        return ""
    
    def _evaluate_condition(self, condition: str) -> bool:
        """Evaluate a conditional expression"""
        # Replace variable references
        condition = self._replace_variables_in_expression(condition)
        
        try:
            # Simple evaluation - in production, you'd want a safer evaluator
            return eval(condition)
        except:
            return False
    
    def _replace_variables_in_expression(self, expr: str) -> str:
        """Replace variable references in an expression"""
        # Find all $$variable patterns
        var_pattern = r'\$\$([a-zA-Z_][a-zA-Z0-9_]*(?:\.[a-zA-Z_][a-zA-Z0-9_]*)*)'
        
        def replace_var(match):
            var_name = match.group(1)
            value = self._get_variable_value(var_name)
            
            if isinstance(value, str):
                return f'"{value}"'
            else:
                return str(value)
        
        return re.sub(var_pattern, replace_var, expr)
    
    def _process_variables(self, content: str, separator: str) -> str:
        """Process variable references and generate output"""
        # Check for iteration patterns (plural to singular)
        iteration_vars = self._find_iteration_variables(content)
        
        if iteration_vars:
            return self._process_iteration(content, iteration_vars, separator)
        else:
            return self._process_simple_variables(content)
    
    def _find_iteration_variables(self, content: str) -> List[Tuple[str, str]]:
        """Find variables that indicate iteration (plural -> singular)"""
        iteration_vars = []
        
        # Find all variable references
        var_pattern = r'\$\$([a-zA-Z_][a-zA-Z0-9_]*)'
        var_matches = re.findall(var_pattern, content)
        
        for var_name in var_matches:
            # Check if this is a singular form of a plural variable
            plural_candidates = [
                var_name + 's',
                var_name + 'es',
                var_name[:-1] if var_name.endswith('s') and len(var_name) > 1 else None
            ]
            
            for plural in plural_candidates:
                if plural and plural in self.variables:
                    plural_value = self.variables[plural]
                    # Check if it's a list or can be split
                    if isinstance(plural_value, list) or isinstance(plural_value, str):
                        iteration_vars.append((plural, var_name))
                        break
        
        return iteration_vars
    
    def _process_iteration(self, content: str, iteration_vars: List[Tuple[str, str]], separator: str) -> str:
        """Process content with iteration variables"""
        results = []
        
        # Get the first iteration variable for now (simple implementation)
        plural_name, singular_name = iteration_vars[0]
        plural_value = self.variables[plural_name]
        
        # Convert to list if it's a string
        if isinstance(plural_value, str):
            # Check for split syntax in the content
            split_pattern = rf'\$\${re.escape(plural_name)}\[\[([^\]]*)\]\]'
            split_match = re.search(split_pattern, content)
            
            if split_match:
                delimiter = split_match.group(1)
                if delimiter == '\\n':
                    delimiter = '\n'
                elif delimiter == '':
                    items = list(plural_value)
                else:
                    items = [item.strip() for item in plural_value.split(delimiter) if item.strip()]
                
                # Replace the split syntax in content
                content = re.sub(split_pattern, '', content)
            else:
                items = [plural_value]
        else:
            items = plural_value
        
        # Iterate over items
        for item in items:
            # Create a copy of variables with the singular variable set
            temp_vars = self.variables.copy()
            temp_vars[singular_name] = item
            
            # Process this iteration
            temp_processor = TemplateProcessor(temp_vars)
            result = temp_processor._process_simple_variables(content)
            results.append(result)
        
        # Handle special separators
        if separator == '\f':
            # File separation - return a special marker
            return '\f'.join(results)
        else:
            return separator.join(results)
    
    def _process_simple_variables(self, content: str) -> str:
        """Process simple variable references and operations"""
        # Pattern to match $$variable.function.function or $$variable+1 etc.
        var_pattern = r'\$\$([a-zA-Z_][a-zA-Z0-9_.]*(?:\+\d+|\-\d+)?(?:\|[^}]+)?)'
        
        def replace_var(match):
            var_expr = match.group(1)
            return str(self._evaluate_variable_expression(var_expr))
        
        return re.sub(var_pattern, replace_var, content)
    
    def _evaluate_variable_expression(self, expr: str) -> Any:
        """Evaluate a variable expression with functions and operations"""
        # Handle piping first
        if '|' in expr:
            parts = expr.split('|')
            result = self._evaluate_variable_expression(parts[0].strip())
            for part in parts[1:]:
                result = self._apply_function_chain(result, part.strip())
            return result
        
        # Handle arithmetic operations
        if '+' in expr or '-' in expr:
            return self._evaluate_arithmetic(expr)
        
        # Handle function chains
        if '.' in expr:
            return self._evaluate_function_chain(expr)
        
        # Simple variable reference
        return self._get_variable_value(expr)
    
    def _evaluate_arithmetic(self, expr: str) -> Any:
        """Evaluate arithmetic expressions"""
        # Simple implementation for +/- operations
        if '+' in expr:
            var_name, increment = expr.split('+', 1)
            var_value = self._get_variable_value(var_name.strip())
            increment_val = int(increment.strip())
            
            # Handle different types
            if isinstance(var_value, str):
                if self._is_date(var_value):
                    date_obj = datetime.strptime(var_value, '%Y-%m-%d')
                    new_date = date_obj + timedelta(days=increment_val)
                    return new_date.strftime('%Y-%m-%d')
                else:
                    try:
                        return str(int(var_value) + increment_val)
                    except ValueError:
                        return var_value
            elif isinstance(var_value, (int, float)):
                return var_value + increment_val
        
        elif '-' in expr:
            var_name, decrement = expr.split('-', 1)
            var_value = self._get_variable_value(var_name.strip())
            decrement_val = int(decrement.strip())
            
            # Similar handling as addition but with subtraction
            if isinstance(var_value, str):
                if self._is_date(var_value):
                    date_obj = datetime.strptime(var_value, '%Y-%m-%d')
                    new_date = date_obj - timedelta(days=decrement_val)
                    return new_date.strftime('%Y-%m-%d')
                else:
                    try:
                        return str(int(var_value) - decrement_val)
                    except ValueError:
                        return var_value
            elif isinstance(var_value, (int, float)):
                return var_value - decrement_val
        
        return self._get_variable_value(expr)
    
    def _evaluate_function_chain(self, expr: str) -> Any:
        """Evaluate a chain of functions on a variable"""
        parts = expr.split('.')
        var_name = parts[0]
        value = self._get_variable_value(var_name)
        
        for func_part in parts[1:]:
            value = self._apply_function(value, func_part)
        
        return value
    
    def _apply_function_chain(self, value: Any, func_chain: str) -> Any:
        """Apply a chain of functions to a value"""
        functions = func_chain.split('.')
        for func in functions:
            value = self._apply_function(value, func.strip())
        return value
    
    def _apply_function(self, value: Any, func_call: str) -> Any:
        """Apply a single function to a value"""
        # Parse function name and arguments
        if '[' in func_call and func_call.endswith(']'):
            func_name = func_call[:func_call.index('[')]
            args_str = func_call[func_call.index('[') + 1:-1]
            
            if func_name == 'slice':
                # Handle slice[start:end]
                if ':' in args_str:
                    start, end = args_str.split(':', 1)
                    start = int(start) if start else None
                    end = int(end) if end else None
                    return self.manipulator.slice_obj(value, start, end)
                else:
                    start = int(args_str)
                    return self.manipulator.slice_obj(value, start)
            
            elif func_name == 'regex':
                return self.manipulator.regex(str(value), args_str)
        
        else:
            func_name = func_call
            
            if hasattr(self.manipulator, func_name):
                func = getattr(self.manipulator, func_name)
                if func_name == 'length':
                    return func(value)
                else:
                    return func(str(value))
        
        return value
    
    def _get_variable_value(self, var_name: str) -> Any:
        """Get a variable value, handling nested access"""
        if var_name in self.variables:
            return self.variables[var_name]
        
        # Handle environment variables
        if var_name.startswith('ENV.'):
            env_var = var_name[4:]
            return os.environ.get(env_var, '')
        
        return f"$${var_name}"  # Return as-is if not found
    
    def _is_date(self, date_str: str) -> bool:
        """Check if a string is a valid date"""
        try:
            datetime.strptime(date_str, '%Y-%m-%d')
            return True
        except ValueError:
            return False


class TemplateManager:
    """Manages template files and operations"""
    
    def __init__(self, config: ConfigManager):
        self.config = config
        self.template_dir = config.get_template_dir()
    
    def list_templates(self) -> List[str]:
        """List all available templates"""
        templates = []
        for file_path in self.template_dir.glob('*.tmpl'):
            templates.append(file_path.stem)
        return sorted(templates)
    
    def create_template(self, name: str, content: str):
        """Create a new template"""
        template_path = self.template_dir / f"{name}.tmpl"
        with open(template_path, 'w', encoding='utf-8') as f:
            f.write(content)
    
    def get_template(self, name: str) -> str:
        """Get template content"""
        template_path = self.template_dir / f"{name}.tmpl"
        if not template_path.exists():
            raise SanstrError(f"Template '{name}' not found")
        
        with open(template_path, 'r', encoding='utf-8') as f:
            return f.read()
    
    def delete_template(self, name: str):
        """Delete a template"""
        template_path = self.template_dir / f"{name}.tmpl"
        if not template_path.exists():
            raise SanstrError(f"Template '{name}' not found")
        
        template_path.unlink()
    
    def edit_template(self, name: str):
        """Edit a template using the default editor"""
        template_path = self.template_dir / f"{name}.tmpl"
        if not template_path.exists():
            raise SanstrError(f"Template '{name}' not found")
        
        editor = self.config.get_editor()
        try:
            subprocess.run([editor, str(template_path)], check=True)
        except subprocess.CalledProcessError:
            raise SanstrError(f"Failed to open editor: {editor}")


class ReplacementProcessor:
    """Handles replacement operations"""
    
    def __init__(self, mode: str = 'content'):
        self.mode = mode
    
    def process_replacement(self, input_path: str, output_path: str, 
                          replacement_pattern: str, dry_run: bool = False) -> List[str]:
        """Process replacement operations"""
        if '->' not in replacement_pattern:
            raise SanstrError("Invalid replacement pattern. Use 'find->replace' syntax")
        
        find_pattern, replace_pattern = replacement_pattern.split('->', 1)
        find_pattern = find_pattern.strip()
        replace_pattern = replace_pattern.strip()
        
        input_path_obj = Path(input_path)
        output_path_obj = Path(output_path)
        
        operations = []
        
        if input_path_obj.is_file():
            if self.mode == 'content':
                operations.extend(self._process_file_content(
                    input_path_obj, output_path_obj, find_pattern, replace_pattern, dry_run))
            elif self.mode == 'filename':
                operations.extend(self._process_filename(
                    input_path_obj, output_path_obj, find_pattern, replace_pattern, dry_run))
        
        elif input_path_obj.is_dir():
            operations.extend(self._process_directory(
                input_path_obj, output_path_obj, find_pattern, replace_pattern, dry_run))
        
        return operations
    
    def _process_file_content(self, input_file: Path, output_file: Path,
                            find_pattern: str, replace_pattern: str, dry_run: bool) -> List[str]:
        """Process content replacement in a file"""
        operations = []
        
        try:
            with open(input_file, 'r', encoding='utf-8') as f:
                content = f.read()
            
            # Perform replacement
            new_content = content.replace(find_pattern, replace_pattern)
            
            if content != new_content:
                operation = f"Replace '{find_pattern}' with '{replace_pattern}' in {input_file}"
                operations.append(operation)
                
                if not dry_run:
                    # Ensure output directory exists
                    output_file.parent.mkdir(parents=True, exist_ok=True)
                    
                    with open(output_file, 'w', encoding='utf-8') as f:
                        f.write(new_content)
        
        except Exception as e:
            raise SanstrError(f"Error processing file {input_file}: {e}")
        
        return operations
    
    def _process_filename(self, input_file: Path, output_dir: Path,
                         find_pattern: str, replace_pattern: str, dry_run: bool) -> List[str]:
        """Process filename replacement"""
        operations = []
        
        # Handle wildcards in find pattern
        if '*' in find_pattern:
            # This is a wildcard pattern
            pattern_parts = find_pattern.split('*')
            if len(pattern_parts) == 2:
                prefix, suffix = pattern_parts
                filename = input_file.name
                
                if filename.startswith(prefix) and filename.endswith(suffix):
                    # Extract the wildcard part
                    wildcard_part = filename[len(prefix):-len(suffix)] if suffix else filename[len(prefix):]
                    
                    # Apply replacement pattern
                    new_name = replace_pattern.replace('*', wildcard_part)
                    
                    new_path = output_dir / new_name
                    operation = f"Rename {input_file} to {new_path}"
                    operations.append(operation)
                    
                    if not dry_run:
                        output_dir.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(input_file, new_path)
        else:
            # Simple find/replace in filename
            old_name = input_file.name
            new_name = old_name.replace(find_pattern, replace_pattern)
            
            if old_name != new_name:
                new_path = output_dir / new_name
                operation = f"Rename {input_file} to {new_path}"
                operations.append(operation)
                
                if not dry_run:
                    output_dir.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(input_file, new_path)
        
        return operations
    
    def _process_directory(self, input_dir: Path, output_dir: Path,
                          find_pattern: str, replace_pattern: str, dry_run: bool) -> List[str]:
        """Process directory replacement operations"""
        operations = []
        
        for file_path in input_dir.rglob('*'):
            if file_path.is_file():
                # Calculate relative path
                relative_path = file_path.relative_to(input_dir)
                
                if self.mode == 'content':
                    # Process file content
                    output_file = output_dir / relative_path
                    operations.extend(self._process_file_content(
                        file_path, output_file, find_pattern, replace_pattern, dry_run))
                
                elif self.mode == 'filename':
                    # Process filename
                    new_filename = file_path.name.replace(find_pattern, replace_pattern)
                    if new_filename != file_path.name:
                        output_file = output_dir / relative_path.parent / new_filename
                        operation = f"Rename {file_path} to {output_file}"
                        operations.append(operation)
                        
                        if not dry_run:
                            output_file.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(file_path, output_file)
                    else:
                        # Copy file as-is if no rename needed
                        output_file = output_dir / relative_path
                        if not dry_run:
                            output_file.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(file_path, output_file)
        
        return operations


class EscapeProcessor:
    """Handles escaping of sanstr-specific characters"""
    
    @staticmethod
    def escape_content(content: str) -> str:
        """Escape all sanstr-reserved characters"""
        # Order matters - escape backslashes first
        content = content.replace('\\', '\\\\')
        content = content.replace('{{', '\\{{')
        content = content.replace('}}', '\\}}')
        content = content.replace('$', '\\$')
        content = content.replace('[[', '\\[[')
        content = content.replace(']]', '\\]]')
        content = content.replace('->', '\\->')
        content = content.replace('|', '\\|')
        
        return content
    
    @staticmethod
    def process_escape_command(input_file: str, output_file: Optional[str] = None):
        """Process the escape command"""
        input_path = Path(input_file)
        
        if not input_path.exists():
            raise SanstrError(f"Input file not found: {input_file}")
        
        try:
            with open(input_path, 'r', encoding='utf-8') as f:
                content = f.read()
        except Exception as e:
            raise SanstrError(f"Error reading input file: {e}")
        
        escaped_content = EscapeProcessor.escape_content(content)
        
        if output_file:
            try:
                with open(output_file, 'w', encoding='utf-8') as f:
                    f.write(escaped_content)
            except Exception as e:
                raise SanstrError(f"Error writing output file: {e}")
        else:
            print(escaped_content)


class SanstrCLI:
    """Main CLI interface for sanstr"""
    
    def __init__(self):
        self.config = ConfigManager()
        self.template_manager = TemplateManager(self.config)
    
    def run(self):
        """Main entry point"""
        parser = self.create_parser()
        args = parser.parse_args()
        
        try:
            # Handle subcommands
            if args.command in ['template', 'escape']:
                if hasattr(args, 'func'):
                    args.func(args)
                else:
                    parser.print_help()
            # Handle main processing (template or replacement)
            elif args.pattern:
                self.main_command(args)
            else:
                parser.print_help()
        except SanstrError as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(1)
        except KeyboardInterrupt:
            print("\nOperation cancelled", file=sys.stderr)
            sys.exit(1)
    
    def create_parser(self):
        """Create the argument parser"""
        parser = argparse.ArgumentParser(
            prog='sanstr',
            description='A powerful string manipulation language and utility',
            formatter_class=argparse.RawDescriptionHelpFormatter
        )
        
        subparsers = parser.add_subparsers(dest='command')
        
        # Template management commands
        template_parser = subparsers.add_parser('template', help='Manage templates')
        template_subparsers = template_parser.add_subparsers(dest='template_command')
        
        # Template list
        list_parser = template_subparsers.add_parser('list', help='List all templates')
        list_parser.set_defaults(func=self.template_list)
        
        # Template create
        create_parser = template_subparsers.add_parser('create', help='Create a new template')
        create_parser.set_defaults(func=self.template_create)
        
        # Template edit
        edit_parser = template_subparsers.add_parser('edit', help='Edit an existing template')
        edit_parser.set_defaults(func=self.template_edit)
        
        # Template delete
        delete_parser = template_subparsers.add_parser('delete', help='Delete a template')
        delete_parser.set_defaults(func=self.template_delete)
        
        # Escape command
        escape_parser = subparsers.add_parser('escape', help='Escape sanstr-reserved characters')
        escape_parser.add_argument('--input', required=True, help='Input file to escape')
        escape_parser.add_argument('--output', help='Output file (prints to stdout if not provided)')
        escape_parser.set_defaults(func=self.escape_command)
        
        # Main processing command (default)
        main_parser = subparsers.add_parser('process', help='Process template or replacement')
        main_parser.add_argument('pattern', help='Template file or replacement pattern')
        main_parser.add_argument('--input', help='Input file or directory')
        main_parser.add_argument('--output', help='Output file or directory')
        main_parser.add_argument('--declaration', help='Declaration file or directory')
        main_parser.add_argument('--mode', choices=['content', 'filename'], default='content',
                            help='Operation mode: content or filename replacement')
        main_parser.add_argument('--dry-run', action='store_true',
                            help='Preview changes without executing them')
        main_parser.add_argument('-v', '--verbose', action='store_true',
                            help='Enable verbose output')
        main_parser.set_defaults(func=self.main_command)
        
        return parser
        
    def template_create(self, args):
        """Create a new template"""
        print("Enter your template content (press Ctrl+D on Unix/Ctrl+Z on Windows when done):")
        
        try:
            lines = []
            while True:
                try:
                    line = input()
                    lines.append(line)
                except EOFError:
                    break
            
            content = '\n'.join(lines)
            
            name = input("\nEnter template name (without .tmpl extension): ").strip()
            if not name:
                raise SanstrError("Template name cannot be empty")
            
            self.template_manager.create_template(name, content)
            print(f"Template '{name}' created successfully.")
            
        except KeyboardInterrupt:
            print("\nTemplate creation cancelled.")
            
    def template_list(self, args):
        """List all available templates"""
        templates = self.template_manager.list_templates()
        if templates:
            print("Available templates:")
            for template in templates:
                print(f"  - {template}")
        else:
            print("No templates found.")
    
    def template_edit(self, args):
        """Edit an existing template"""
        templates = self.template_manager.list_templates()
        if not templates:
            print("No templates available to edit.")
            return
        
        print("Available templates:")
        for i, template in enumerate(templates, 1):
            print(f"{i}. {template}")
        
        try:
            choice = input("\nEnter template number to edit: ").strip()
            index = int(choice) - 1
            
            if 0 <= index < len(templates):
                template_name = templates[index]
                self.template_manager.edit_template(template_name)
            else:
                print("Invalid selection.")
        
        except ValueError:
            print("Please enter a valid number.")
        except KeyboardInterrupt:
            print("\nEdit cancelled.")
    
    def template_delete(self, args):
        """Delete an existing template"""
        templates = self.template_manager.list_templates()
        if not templates:
            print("No templates available to delete.")
            return
        
        print("Available templates:")
        for i, template in enumerate(templates, 1):
            print(f"{i}. {template}")
        
        try:
            choice = input("\nEnter template number to delete: ").strip()
            index = int(choice) - 1
            
            if 0 <= index < len(templates):
                template_name = templates[index]
                confirm = input(f"Are you sure you want to delete '{template_name}'? (y/N): ")
                
                if confirm.lower() in ('y', 'yes'):
                    self.template_manager.delete_template(template_name)
                    print(f"Template '{template_name}' deleted.")
                else:
                    print("Deletion cancelled.")
            else:
                print("Invalid selection.")
        
        except ValueError:
            print("Please enter a valid number.")
        except KeyboardInterrupt:
            print("\nDeletion cancelled.")
    
    def escape_command(self, args):
        """Handle escape command"""
        EscapeProcessor.process_escape_command(args.input, args.output)
    
    def main_command(self, args):
        """Handle main processing commands"""
        if not args.pattern:
            # Show help if no pattern provided
            parser = self.create_parser()
            parser.print_help()
            return
        
        # Determine if this is a template or replacement pattern
        if args.pattern.endswith('.tmpl') or not '->' in args.pattern:
            self.process_template(args)
        else:
            self.process_replacement(args)
    
    def process_template(self, args):
        """Process template-based operations"""
        if not args.declaration:
            raise SanstrError("Declaration file/directory required for template processing")
        
        # Parse variables
        variable_parser = VariableParser(args.declaration)
        variables = variable_parser.get_all_variables()
        
        if args.verbose:
            print("Parsed variables:")
            for key, value in variables.items():
                print(f"  {key}: {value}")
        
        # Get template content
        if args.pattern.endswith('.tmpl'):
            # Template file
            template_name = args.pattern[:-5]  # Remove .tmpl extension
            template_content = self.template_manager.get_template(template_name)
        else:
            # Direct template content or template file path
            pattern_path = Path(args.pattern)
            if pattern_path.exists():
                with open(pattern_path, 'r', encoding='utf-8') as f:
                    template_content = f.read()
            else:
                # Treat as direct template content
                template_content = args.pattern
        
        # Process template
        processor = TemplateProcessor(variables)
        result = processor.process_template(template_content)
        
        if args.verbose:
            print("Template processing complete.")
        
        # Handle output
        if args.output:
            output_path = Path(args.output)
            
            # Handle file separation
            if '\f' in result:
                # Multiple files
                file_contents = result.split('\f')
                output_path.mkdir(parents=True, exist_ok=True)
                
                for i, content in enumerate(file_contents):
                    file_path = output_path / f"output_{i+1}.txt"
                    if not args.dry_run:
                        with open(file_path, 'w', encoding='utf-8') as f:
                            f.write(content)
                    
                    if args.dry_run:
                        print(f"Would create: {file_path}")
                        print(f"Content preview:\n{content[:200]}...")
                    else:
                        print(f"Created: {file_path}")
            else:
                # Single output
                if not args.dry_run:
                    output_path.parent.mkdir(parents=True, exist_ok=True)
                    with open(output_path, 'w', encoding='utf-8') as f:
                        f.write(result)
                    print(f"Output written to: {output_path}")
                else:
                    print(f"Would write to: {output_path}")
                    print(f"Content preview:\n{result[:200]}...")
        else:
            # Print to stdout
            print(result)
    
    def process_replacement(self, args):
        """Process replacement operations"""
        if not args.input:
            raise SanstrError("Input file/directory required for replacement operations")
        
        if not args.output:
            raise SanstrError("Output file/directory required for replacement operations")
        
        processor = ReplacementProcessor(args.mode)
        operations = processor.process_replacement(
            args.input, args.output, args.pattern, args.dry_run
        )
        
        if args.dry_run:
            if operations:
                print("Planned operations:")
                for operation in operations:
                    print(f"  - {operation}")
            else:
                print("No operations would be performed.")
        else:
            if operations:
                print("Completed operations:")
                for operation in operations:
                    print(f"  ✓ {operation}")
            else:
                print("No operations performed.")


def main():
    """Entry point for the sanstr command"""
    cli = SanstrCLI()
    cli.run()


if __name__ == '__main__':
    main()