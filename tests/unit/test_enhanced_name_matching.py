#!/usr/bin/env python3
"""
Test suite for enhanced name matching functionality.

This test suite ensures that the enhanced_name_match function correctly handles
cases that the standard is_name_match function misses, particularly:
- Initial-to-full-name matching with surname variations
- Apostrophe and diacritic differences in surnames
- Polish and other international name variations
"""

import unittest
import sys
import os

# Add src to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', 'src'))

from refchecker.utils.text_utils import compare_authors, enhanced_name_match, surname_similarity


class TestEnhancedNameMatching(unittest.TestCase):
    """Test enhanced name matching functionality"""
    
    def test_wawrzynski_case(self):
        """Test the specific Wawrzynski case that was reported"""
        test_cases = [
            ("P. Wawrzy'nski", "Pawel Wawrzynski"),
            ("Pawel Wawrzynski", "P. Wawrzy'nski"),
        ]
        
        for name1, name2 in test_cases:
            with self.subTest(pair=f"{name1} vs {name2}"):
                result = enhanced_name_match(name1, name2)
                self.assertTrue(result, 
                              f"Should match: '{name1}' vs '{name2}'")
    
    def test_surname_similarity(self):
        """Test surname similarity function"""
        test_cases = [
            ("Wawrzy'nski", "Wawrzynski", True),
            ("García", "Garcia", True),
            ("Müller", "Muller", True),
            ("O'Connor", "OConnor", True),
            ("D'Angelo", "DAngelo", True),
            ("Smith", "Jones", False),
            ("Johnson", "Jackson", False),
        ]
        
        for surname1, surname2, expected in test_cases:
            with self.subTest(pair=f"{surname1} vs {surname2}"):
                result = surname_similarity(surname1, surname2)
                self.assertEqual(result, expected,
                               f"Surname similarity failed for '{surname1}' vs '{surname2}'")
    
    def test_initial_to_full_name_matching(self):
        """Test initial to full name matching with surname variations"""
        test_cases = [
            ("P. Wawrzy'nski", "Pawel Wawrzynski"),
            ("J. García", "José García"), 
            ("F. Müller", "François Müller"),
            ("M. O'Connor", "Michael O'Connor"),
            ("S. D'Angelo", "Sofia D'Angelo"),
        ]
        
        for initial_form, full_form in test_cases:
            with self.subTest(pair=f"{initial_form} vs {full_form}"):
                # Test both directions
                result1 = enhanced_name_match(initial_form, full_form)
                result2 = enhanced_name_match(full_form, initial_form)
                
                self.assertTrue(result1, 
                              f"Should match: '{initial_form}' vs '{full_form}'")
                self.assertTrue(result2,
                              f"Should match: '{full_form}' vs '{initial_form}'")
    
    def test_enhanced_vs_standard_matching(self):
        """Test cases where enhanced matching succeeds but standard might fail"""
        # These are cases that might fail with standard matching but should work with enhanced
        test_cases = [
            ("P. Wawrzy'nski", "Pawel Wawrzynski"),
            ("M. Bowling.", "Michael Bowling"),
            ("José García", "J. Garcia"),
            ("François Müller", "F. Muller"),
        ]
        
        for name1, name2 in test_cases:
            with self.subTest(pair=f"{name1} vs {name2}"):
                result = enhanced_name_match(name1, name2)
                self.assertTrue(result,
                              f"Enhanced matching should succeed for '{name1}' vs '{name2}'")
    
    def test_negative_cases(self):
        """Test cases that should not match"""
        test_cases = [
            ("P. Smith", "John Doe"),
            ("M. Johnson", "Sarah Wilson"),
            ("A. Garcia", "B. Martinez"),
        ]
        
        for name1, name2 in test_cases:
            with self.subTest(pair=f"{name1} vs {name2}"):
                result = enhanced_name_match(name1, name2)
                self.assertFalse(result,
                               f"Should not match: '{name1}' vs '{name2}'")
    
    def test_edge_cases(self):
        """Test edge cases for enhanced name matching"""
        test_cases = [
            ("", "John Doe", False),
            ("John Doe", "", False),
            ("", "", False),
            ("A", "A", True),  # Single letters should match
            ("P.", "Pawel", False),  # Just initial vs just first name (no surname)
        ]
        
        for name1, name2, expected in test_cases:
            with self.subTest(pair=f"{repr(name1)} vs {repr(name2)}"):
                result = enhanced_name_match(name1, name2)
                self.assertEqual(result, expected,
                               f"Edge case failed for {repr(name1)} vs {repr(name2)}")
    
    def test_fallback_to_standard_matching(self):
        """Test that enhanced matching falls back to standard matching for regular cases"""
        # These should work with standard matching, so enhanced should also work
        test_cases = [
            ("John Smith", "John Smith"),
            ("J. Smith", "J. Smith"),
            ("María González", "María González"),
        ]
        
        for name1, name2 in test_cases:
            with self.subTest(pair=f"{name1} vs {name2}"):
                result = enhanced_name_match(name1, name2)
                self.assertTrue(result,
                              f"Should match through standard logic: '{name1}' vs '{name2}'")
    
    def test_real_world_academic_cases(self):
        """Test real-world academic name variations"""
        test_cases = [
            ("P. Wawrzy'nski", "Pawel Wawrzynski"),
            ("M. Bowling.", "Michael Bowling"),
            ("S. Levine", "Sergey Levine"),
            ("V. Koltun", "Vladlen Koltun"),
            ("Y. Bengio", "Yoshua Bengio"),
            ("G. Hinton", "Geoffrey Hinton"),
        ]
        
        for bib_name, db_name in test_cases:
            with self.subTest(pair=f"{bib_name} vs {db_name}"):
                result = enhanced_name_match(bib_name, db_name)
                self.assertTrue(result,
                              f"Real-world case should match: '{bib_name}' vs '{db_name}'")

    def test_compound_surname_and_middle_name_variants(self):
        """Test compound surname spacing and middle initial vs full name."""
        cited = "Jose M. Buades-Rubio"
        correct = "Jose Maria Buades Rubio"

        self.assertTrue(enhanced_name_match(cited, correct))
        self.assertTrue(enhanced_name_match(correct, cited))

    def test_apostrophe_encoded_accent_variants(self):
        """Test accent placeholder apostrophes inside surnames."""
        cited = "Manuela González-González"
        correct = "Manuela Gonz'alez-Gonz'alez"

        self.assertTrue(enhanced_name_match(cited, correct))
        self.assertTrue(enhanced_name_match(correct, cited))

    def test_curly_apostrophe_initial_matches_full_name(self):
        """Curly apostrophes should not block initial-to-full-name author matches."""
        cited = "Sidney D'Mello"
        correct = "S. D’Mello"

        self.assertTrue(enhanced_name_match(cited, correct))
        self.assertTrue(enhanced_name_match(correct, cited))

    def test_compare_authors_accepts_curly_apostrophe_variant(self):
        """Author list comparison should accept curly apostrophe surname variants."""
        match_result, error_message = compare_authors(["Sidney D'Mello"], ["S. D’Mello"])

        self.assertTrue(match_result, error_message)
        self.assertEqual(error_message, "Authors match")
    def test_name_token_reorder_li_erran_li(self):
        """'Erran Li Li' and 'Li Erran Li' are the same person with reordered name parts."""
        self.assertTrue(enhanced_name_match("Erran Li Li", "Li Erran Li"))
        self.assertTrue(enhanced_name_match("Li Erran Li", "Erran Li Li"))

    def test_name_suffix(self):
        """A suffix may be missing on one side, but Jr. and Sr. are different people."""
        self.assertTrue(enhanced_name_match("Doe Jr., John A.", "John A Doe"))
        self.assertTrue(enhanced_name_match("John A. Doe", "John A. Doe Jr."))
        self.assertFalse(enhanced_name_match("John A. Doe Jr.", "John A. Doe Sr."))
        self.assertFalse(enhanced_name_match("Doe Jr., John A.", "Robert Doe"))

    def test_missing_author_with_suffix_present(self):
        """A missing author is still reported when another one has a suffix."""
        match_result, _ = compare_authors(["Doe Jr., John A."], ["John A Doe", "Mary Smith"])
        self.assertFalse(match_result)

    def test_compare_authors_with_reordered_name_et_al(self):
        """Author list with 'Erran Li Li' vs 'Li Erran Li' and et al should match."""
        cited = ["Manling Li", "Tony Lee", "Erran Li Li", "Ruohan Zhang", "et al"]
        correct = ["Manling Li", "Tony Lee", "Li Erran Li", "Ruohan Zhang", "Weiyu Liu"]
        match_result, error_message = compare_authors(cited, correct)
        self.assertTrue(match_result, error_message)

    def test_compare_authors_accepts_reported_false_positives(self):
        """Test full author list comparison for the reported false positives."""
        cases = [
            (["F. Xavier Gaya-Morey", "Jose M. Buades-Rubio", "Philippe Palanque", "Raquel Lacuesta", "Cristina Manresa-Yee"],
             ["F. Xavier Gaya-Morey", "Jose Maria Buades Rubio", "Philippe Palanque", "Raquel Lacuesta", "Cristina Manresa-Yee"]),
            (["Manuela González-González"],
             ["Manuela Gonz'alez-Gonz'alez"]),
        ]

        for cited_authors, correct_authors in cases:
            with self.subTest(cited_authors=cited_authors, correct_authors=correct_authors):
                match_result, error_message = compare_authors(cited_authors, correct_authors)
                self.assertTrue(match_result, error_message)
                self.assertEqual(error_message, "Authors match")


if __name__ == '__main__':
    unittest.main()
