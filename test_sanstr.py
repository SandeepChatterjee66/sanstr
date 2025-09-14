#!/usr/bin/env python3
"""
Test suite for sanstr string manipulation tool
Run with: python -m pytest test_sanstr.py -v
"""

import unittest
import tempfile
import shutil
import os
from pathlib import Path
from datetime import datetime

# Assuming sanstr.py is in the same directory
from sanstr import (
    VariableParser, TemplateProcessor, StringManipulator,
    ReplacementProcessor, EscapeProcessor, ConfigManager,
    TemplateManager, SanstrError
)


class TestVariableParser(unittest.TestCase):
    """Test the VariableParser class"""
    
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())
        
    def tearDown(self):
        shutil.rmtree(self.temp_dir)
    
    def test_simple_variables(self):
        """Test parsing simple variable declarations"""
        decl_file = self.temp_dir / "test.txt"
        decl_file.write_text("""
name = "John Doe"
age = 30
height = 5.9
title = ''' Software Engineer '''
        """)
        
        parser = VariableParser(str(decl_file))
        variables = parser.get_all_variables()
        
        self.assertEqual(variables['name'], "John Doe")
        self.assertEqual(variables['age'], 30)
        self.assertEqual(variables['height'], 5.9)
        self.assertEqual(variables['title'], " Software Engineer ")
    
    def test_multiline_strings(self):
        """Test parsing multi-line string declarations"""
        decl_file = self.temp_dir / "test.txt"
        decl_file.write_text("""
names = ''''
Alice
Bob
Charlie
'''
        """)
        
        parser = VariableParser(str(decl_file))
        variables = parser.get_all_variables()
        
        expected = "Alice\nBob\nCharlie"
        self.assertEqual(variables['names'], expected)
    
    def test_ranges(self):
        """Test parsing range declarations"""
        decl_file = self.temp_dir / "test.txt"
        decl_file.write_text("""
numbers = 1...5
letters = a...e
dates = 2024-01-01...2024-01-03
padded = 01...05
        """)
        
        parser = VariableParser(str(decl_file))
        variables = parser.get_all_variables()
        
        self.assertEqual(variables['numbers'], [1, 2, 3, 4, 5])
        self.assertEqual(variables['letters'], ['a', 'b', 'c', 'd', 'e'])
        self.assertEqual(variables['dates'], ['2024-01-01', '2024-01-02', '2024-01-03'])
        self.assertEqual(variables['padded'], ['01', '02', '03', '04', '05'])


class TestStringManipulator(unittest.TestCase):
    """Test the StringManipulator class"""
    
    def test_case_conversions(self):
        """Test case conversion functions"""
        text = "Hello World"
        
        self.assertEqual(StringManipulator.lower(text), "hello world")
        self.assertEqual(StringManipulator.upper(text), "HELLO WORLD")
        self.assertEqual(StringManipulator.title(text), "Hello World")
    
    def test_camel_case(self):
        """Test camelCase conversion"""
        tests = [
            ("hello_world", "helloWorld"),
            ("hello-world", "helloWorld"),
            ("hello world", "helloWorld"),
            ("HELLO_WORLD", "helloWorld"),
        ]
        
        for input_text, expected in tests:
            with self.subTest(input_text=input_text):
                self.assertEqual(StringManipulator.camel(input_text), expected)
    
    def test_snake_case(self):
        """Test snake_case conversion"""
        tests = [
            ("helloWorld", "hello_world"),
            ("HelloWorld", "hello_world"),
            ("hello-world", "hello_world"),
            ("hello world", "hello_world"),
        ]
        
        for input_text, expected in tests:
            with self.subTest(input_text=input_text):
                self.assertEqual(StringManipulator.snake(input_text), expected)
    
    def test_slice(self):
        """Test slicing functionality"""
        text = "Hello World"
        
        self.assertEqual(StringManipulator.slice_obj(text, 0, 5), "Hello")
        self.assertEqual(StringManipulator.slice_obj(text, 6), "World")
        
        # Test with lists
        items = ['a', 'b', 'c', 'd', 'e']
        self.assertEqual(StringManipulator.slice_obj(items, 1, 4), ['b', 'c', 'd'])
    
    def test_regex(self):
        """Test regex extraction"""
        email = "john.doe@example.com"
        
        # Extract username
        username = StringManipulator.regex(email, r"(.+)@")
        self.assertEqual(username, "john.doe")
        
        # Extract domain
        domain = StringManipulator.regex(email, r"@(.+)")
        self.assertEqual(domain, "example.com")


class TestTemplateProcessor(unittest.TestCase):
    """Test the TemplateProcessor class"""
    
    def test_simple_variable_substitution(self):
        """Test basic variable substitution"""
        variables = {
            'name': 'John',
            'age': 30
        }
        
        processor = TemplateProcessor(variables)
        
        template = "Hello $name, you are $age years old."
        result = processor.process_template(template)
        
        self.assertEqual(result, "Hello John, you are 30 years old.")
    
    def test_string_functions(self):
        """Test string manipulation functions"""
        variables = {
            'name': 'john doe'
        }
        
        processor = TemplateProcessor(variables)
        
        tests = [
            ("$name.upper", "JOHN DOE"),
            ("$name.title", "John Doe"),
            ("$name.camel", "johnDoe"),
            ("$name.len", "8"),
        ]
        
        for template, expected in tests:
            with self.subTest(template=template):
                result = processor.process_template(template)
                self.assertEqual(result, expected)
    
    def test_arithmetic_operations(self):
        """Test arithmetic operations"""
        variables = {
            'age': 25,
            'year': '2024',
            'date': '2024-01-15'
        }
        
        processor = TemplateProcessor(variables)
        
        # Number arithmetic
        result = processor.process_template("$age+5")
        self.assertEqual(result, "30")
        
        # String to number conversion
        result = processor.process_template("$year+1")
        self.assertEqual(result, "2025")
        
        # Date arithmetic
        result = processor.process_template("$date+1")
        self.assertEqual(result, "2024-01-16")
    
    def test_conditionals(self):
        """Test conditional statements"""
        variables = {
            'age': 25,
            'role': 'admin'
        }
        
        processor = TemplateProcessor(variables)
        
        # Simple IF
        template = "{{ IF $age > 18 }}Adult{{ ENDIF }}"
        result = processor.process_template(template)
        self.assertEqual(result, "Adult")
        
        # IF-ELSE
        template = "{{ IF $role == \"admin\" }}Welcome Admin{{ ELSE }}Welcome User{{ ENDIF }}"
        result = processor.process_template(template)
        self.assertEqual(result, "Welcome Admin")
    
    def test_iteration(self):
        """Test iteration over lists"""
        variables = {
            'names': 'Alice\nBob\nCharlie'
        }
        
        processor = TemplateProcessor(variables)
        
        # Test automatic iteration (names -> name)
        template = "{{ Hello $name! }}"
        result = processor.process_template(template)
        
        expected = "Hello Alice!\nHello Bob!\nHello Charlie!"
        self.assertEqual(result, expected)
    
    def test_string_splitting(self):
        """Test string splitting functionality"""
        variables = {
            'items': 'apple,banana,orange',
            'words': 'hello world python'
        }
        
        processor = TemplateProcessor(variables)
        
        # The splitting is tested indirectly through iteration
        # This would need actual template content that uses the split syntax


class TestReplacementProcessor(unittest.TestCase):
    """Test the ReplacementProcessor class"""
    
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())
        
    def tearDown(self):
        shutil.rmtree(self.temp_dir)
    
    def test_content_replacement(self):
        """Test content replacement in files"""
        # Create test file
        test_file = self.temp_dir / "test.txt"
        test_file.write_text("Hello world\nHello universe")
        
        output_file = self.temp_dir / "output.txt"
        
        processor = ReplacementProcessor('content')
        operations = processor.process_replacement(
            str(test_file), str(output_file), "Hello->Hi", dry_run=False
        )
        
        # Check that operation was recorded
        self.assertEqual(len(operations), 1)
        self.assertIn("Replace 'Hello' with 'Hi'", operations[0])
        
        # Check output file content
        result = output_file.read_text()
        self.assertEqual(result, "Hi world\nHi universe")
    
    def test_filename_replacement(self):
        """Test filename replacement"""
        # Create test file
        test_file = self.temp_dir / "old_name.txt"
        test_file.write_text("content")
        
        output_dir = self.temp_dir / "output"
        
        processor = ReplacementProcessor('filename')
        operations = processor.process_replacement(
            str(test_file), str(output_dir), "old->new", dry_run=False
        )
        
        # Check operation
        self.assertEqual(len(operations), 1)
        self.assertIn("Rename", operations[0])
        
        # Check that new file exists
        new_file = output_dir / "new_name.txt"
        self.assertTrue(new_file.exists())
        self.assertEqual(new_file.read_text(), "content")
    
    def test_dry_run(self):
        """Test dry run functionality"""
        test_file = self.temp_dir / "test.txt"
        test_file.write_text("Hello world")
        
        output_file = self.temp_dir / "output.txt"
        
        processor = ReplacementProcessor('content')
        operations = processor.process_replacement(
            str(test_file), str(output_file), "Hello->Hi", dry_run=True
        )
        
        # Check that operation was planned but not executed
        self.assertEqual(len(operations), 1)
        self.assertFalse(output_file.exists())


class TestEscapeProcessor(unittest.TestCase):
    """Test the EscapeProcessor class"""
    
    def test_escape_content(self):
        """Test escaping of reserved characters"""
        content = """
        Variable: $name
        Block: {{content}}
        Split: [[delimiter]]
        Replace: old->new
        Pipe: value|function
        """
        
        escaped = EscapeProcessor.escape_content(content)
        
        self.assertIn(r'\$\$name', escaped)
        self.assertIn(r'\{\{content\}\}', escaped)
        self.assertIn(r'\[\[delimiter\]\]', escaped)
        self.assertIn(r'old\->new', escaped)
        self.assertIn(r'value\|function', escaped)


class TestConfigManager(unittest.TestCase):
    """Test the ConfigManager class"""
    
    def setUp(self):
        # Use temporary directory for testing
        self.original_home = os.environ.get('HOME')
        self.temp_home = tempfile.mkdtemp()
        os.environ['HOME'] = self.temp_home
        
    def tearDown(self):
        if self.original_home:
            os.environ['HOME'] = self.original_home
        else:
            del os.environ['HOME']
        shutil.rmtree(self.temp_home)
    
    def test_config_creation(self):
        """Test configuration directory and file creation"""
        config = ConfigManager()
        
        # Check that config directory was created
        config_dir = Path(self.temp_home) / '.sanstr'
        self.assertTrue(config_dir.exists())
        
        # Check that template directory was created
        template_dir = config_dir / 'templates'
        self.assertTrue(template_dir.exists())
        
        # Check that config file was created
        config_file = Path(self.temp_home) / '.sanstrrc'
        self.assertTrue(config_file.exists())


class TestTemplateManager(unittest.TestCase):
    """Test the TemplateManager class"""
    
    def setUp(self):
        self.original_home = os.environ.get('HOME')
        self.temp_home = tempfile.mkdtemp()
        os.environ['HOME'] = self.temp_home
        
        self.config = ConfigManager()
        self.manager = TemplateManager(self.config)
        
    def tearDown(self):
        if self.original_home:
            os.environ['HOME'] = self.original_home
        else:
            del os.environ['HOME']
        shutil.rmtree(self.temp_home)
    
    def test_create_and_list_templates(self):
        """Test template creation and listing"""
        # Create a template
        template_content = "Hello $name!"
        self.manager.create_template("greeting", template_content)
        
        # List templates
        templates = self.manager.list_templates()
        self.assertIn("greeting", templates)
        
        # Get template content
        content = self.manager.get_template("greeting")
        self.assertEqual(content, template_content)
    
    def test_delete_template(self):
        """Test template deletion"""
        # Create a template
        self.manager.create_template("test", "content")
        
        # Verify it exists
        templates = self.manager.list_templates()
        self.assertIn("test", templates)
        
        # Delete it
        self.manager.delete_template("test")
        
        # Verify it's gone
        templates = self.manager.list_templates()
        self.assertNotIn("test", templates)


class TestIntegration(unittest.TestCase):
    """Integration tests for complete workflows"""
    
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())
        
    def tearDown(self):
        shutil.rmtree(self.temp_dir)
    
    def test_complete_template_workflow(self):
        """Test a complete template processing workflow"""
        # Create declaration file
        decl_file = self.temp_dir / "data.txt"
        decl_file.write_text("""
names = ''''
Alice
Bob
Charlie
'''

greeting = "Welcome"
        """)
        
        # Create template content
        template_content = "{{ $greeting $name! }}"
        
        # Process template
        parser = VariableParser(str(decl_file))
        variables = parser.get_all_variables()
        
        processor = TemplateProcessor(variables)
        result = processor.process_template(template_content)
        
        # Check result
        expected = "Welcome Alice!\nWelcome Bob!\nWelcome Charlie!"
        self.assertEqual(result, expected)
    
    def test_file_replacement_workflow(self):
        """Test a complete file replacement workflow"""
        # Create source directory with files
        source_dir = self.temp_dir / "source"
        source_dir.mkdir()
        
        (source_dir / "file1.txt").write_text("old content here")
        (source_dir / "file2.txt").write_text("more old content")
        
        output_dir = self.temp_dir / "output"
        
        # Process replacement
        processor = ReplacementProcessor('content')
        operations = processor.process_replacement(
            str(source_dir), str(output_dir), "old->new", dry_run=False
        )
        
        # Check results
        self.assertEqual(len(operations), 2)  # Two files processed
        
        # Check output files
        output_file1 = output_dir / "file1.txt"
        output_file2 = output_dir / "file2.txt"
        
        self.assertTrue(output_file1.exists())
        self.assertTrue(output_file2.exists())
        
        self.assertEqual(output_file1.read_text(), "new content here")
        self.assertEqual(output_file2.read_text(), "more new content")


if __name__ == '__main__':
    # Run the tests
    unittest.main(verbosity=2)