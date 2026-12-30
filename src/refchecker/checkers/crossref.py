#!/usr/bin/env python3
"""
CrossRef API Client for Reference Verification

This module provides functionality to verify references using the CrossRef API.
CrossRef maintains metadata for over 165 million research outputs from 20,000+ members
and is particularly strong for publisher-registered content with DOIs.

Usage:
    from crossref import CrossRefReferenceChecker
    
    # Initialize the checker
    checker = CrossRefReferenceChecker(email="your@email.com")  # Email for polite pool
    
    # Verify a reference
    reference = {
        'title': 'Title of the paper',
        'authors': ['Author 1', 'Author 2'],
        'year': 2020,
        'doi': '10.1000/xyz123',
        'raw_text': 'Full citation text'
    }
    
    verified_data, errors, url = checker.verify_reference(reference)
"""

import requests
import time
import logging
import re
from typing import Dict, List, Tuple, Optional, Any, Union
from urllib.parse import quote_plus
from refchecker.utils.doi_utils import compare_dois, extract_doi_from_url
from refchecker.utils.text_utils import (
    normalize_author_name, normalize_text, clean_title_basic, find_best_match,
    is_name_match, compare_authors, clean_title_for_search,
    compare_titles_with_latex_cleaning, are_venues_substantially_different,
    calculate_title_similarity, strip_latex_commands,
)
from refchecker.utils.error_utils import (
    format_year_mismatch, format_doi_mismatch, format_title_mismatch,
    create_venue_warning,
)
from refchecker.config.settings import get_config

# Set up logging
logger = logging.getLogger(__name__)


def _normalize_crossref_work(work: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Flatten CrossRef's list-valued metadata fields to plain strings.

    CrossRef returns `"title": ["Attention Is All You Need"]` — a list, even for
    a single title — and does the same for `container-title`, `short-container-title`
    and `subtitle`. The title-search paths already unwrap this before matching,
    but the DOI lookup returned the raw message, so a DOI-verified reference
    carried a *list* in `title`. That value is copied straight into the
    "corrected reference" the user sees, which rendered as
    `['Attention Is All You Need']`, and any consumer calling `.strip()` on it
    raises `AttributeError`.

    Normalizing here keeps the returned shape identical no matter which lookup
    path found the work.
    """
    if not work:
        return work
    normalized = dict(work)
    for key in ('title', 'container-title', 'short-container-title', 'subtitle'):
        value = normalized.get(key)
        if isinstance(value, list):
            normalized[key] = str(value[0]) if value else ''
    return normalized

# Get configuration
config = get_config()
SIMILARITY_THRESHOLD = config["text_processing"]["similarity_threshold"]

class CrossRefReferenceChecker:
    """
    A class to verify references using the CrossRef API
    """
    
    def __init__(self, email: Optional[str] = None):
        """
        Initialize the CrossRef API client
        
        Args:
            email: Optional email for polite pool access (better performance)
        """
        self.base_url = "https://api.crossref.org"
        self.headers = {
            "Accept": "application/json",
            "User-Agent": "RefChecker/1.0.0 (https://github.com/markrussinovich/refchecker)"
        }
        
        # Add email to headers for polite pool access
        if email:
            self.headers["User-Agent"] += f"; mailto:{email}"
        
        # Rate limiting parameters - CrossRef has variable rate limits
        self.request_delay = 0.05  # 50ms between requests (20 req/sec conservative)
        self.max_retries = 3
        self.backoff_factor = 2
    
    def search_works(self, query: str, year: Optional[int] = None, limit: int = 5) -> List[Dict[str, Any]]:
        from refchecker.utils.cache_utils import cached_api_response, cache_api_response
        cache_q = f"{query}|{year}|{limit}"
        hit = cached_api_response(getattr(self, 'cache_dir', None), 'crossref', 'search_works', cache_q)
        if hit is not None:
            return hit
        result = self._search_works_uncached(query, year, limit)
        cache_api_response(getattr(self, 'cache_dir', None), 'crossref', 'search_works', cache_q, result)
        return result

    def _search_works_uncached(self, query: str, year: Optional[int] = None, limit: int = 5) -> List[Dict[str, Any]]:
        """
        Returns:
            List of work data dictionaries
        """
        endpoint = f"{self.base_url}/works"
        
        params = {
            "query": query,
            "rows": min(limit, 20),  # Limit for performance
            "select": "DOI,title,author,published,publisher,container-title,type,URL,link,abstract,subject,is-referenced-by-count,references-count,funder"
        }
        
        # Add year filter if provided
        if year:
            params["filter"] = f"from-pub-date:{year},until-pub-date:{year}"
        
        # Make the request with retries and backoff
        for attempt in range(self.max_retries):
            try:
                # Add delay to respect rate limits
                time.sleep(self.request_delay)
                
                response = requests.get(endpoint, headers=self.headers, params=params, timeout=30)
                
                # Check for rate limiting
                if response.status_code == 429:
                    # Check if rate limit info is in headers
                    retry_after = response.headers.get('Retry-After')
                    if retry_after:
                        wait_time = int(retry_after) + 1
                    else:
                        wait_time = self.request_delay * (self.backoff_factor ** attempt) + 1
                    
                    logger.debug(f"CrossRef rate limit exceeded. Retrying in {wait_time} seconds...")
                    time.sleep(wait_time)
                    continue
                
                # Check for other errors
                response.raise_for_status()
                
                # Parse the response
                data = response.json()
                results = data.get('message', {}).get('items', [])
                
                logger.debug(f"CrossRef search returned {len(results)} results for query: {query[:50]}...")
                return results
                
            except requests.exceptions.RequestException as e:
                wait_time = self.request_delay * (self.backoff_factor ** attempt) + 1
                logger.debug(f"CrossRef request failed: {str(e)}. Retrying in {wait_time:.2f} seconds...")
                time.sleep(wait_time)
        
        # If we get here, all retries failed
        logger.warning(f"Failed to search CrossRef after {self.max_retries} attempts")
        return []
    
    def search_works_bibliographic(
        self,
        bib_string: str,
        year: Optional[int] = None,
        limit: int = 5,
    ) -> List[Dict[str, Any]]:
        """
        Fuzzy-match an unstructured citation string against CrossRef's
        `query.bibliographic` endpoint. This is Crossref's purpose-built
        search for raw bibliography lines — much better recall than the
        title-only `query` parameter when the citation has odd
        punctuation, abbreviated venue names, or page numbers mashed in.

        Used as a fallback after the title-only search fails so we
        recover papers the cleaner pipeline missed (typically when the
        cited title in the PDF was mangled by extraction).
        """
        from refchecker.utils.cache_utils import cached_api_response, cache_api_response
        cache_q = f"bib|{bib_string}|{year}|{limit}"
        hit = cached_api_response(getattr(self, 'cache_dir', None), 'crossref', 'search_bib', cache_q)
        if hit is not None:
            return hit
        result = self._search_works_bibliographic_uncached(bib_string, year, limit)
        cache_api_response(getattr(self, 'cache_dir', None), 'crossref', 'search_bib', cache_q, result)
        return result

    def _search_works_bibliographic_uncached(
        self,
        bib_string: str,
        year: Optional[int] = None,
        limit: int = 5,
    ) -> List[Dict[str, Any]]:
        if not bib_string or not bib_string.strip():
            return []
        endpoint = f"{self.base_url}/works"
        params = {
            "query.bibliographic": bib_string,
            "rows": min(limit, 20),
            "select": "DOI,title,author,published,published-print,published-online,issued,created,publisher,container-title,type,URL,link,abstract,subject,is-referenced-by-count,references-count,funder",
        }
        if year:
            # Widen the window to year±1 for the bib fallback. This is
            # the path that catches refs the title search missed, so we
            # want preprint-vs-journal-year drift to land inside the
            # filter; the graded year penalty in find_best_match still
            # downranks the candidate appropriately.
            try:
                y = int(year)
                params["filter"] = f"from-pub-date:{y - 1},until-pub-date:{y + 1}"
            except (TypeError, ValueError):
                pass
        for attempt in range(self.max_retries):
            try:
                time.sleep(self.request_delay)
                response = requests.get(endpoint, headers=self.headers, params=params, timeout=30)
                if response.status_code == 429:
                    retry_after = response.headers.get('Retry-After')
                    wait_time = int(retry_after) + 1 if retry_after else self.request_delay * (self.backoff_factor ** attempt) + 1
                    logger.debug(f"CrossRef rate limit exceeded (bib). Retrying in {wait_time}s")
                    time.sleep(wait_time)
                    continue
                response.raise_for_status()
                data = response.json()
                results = data.get('message', {}).get('items', [])
                logger.debug(f"CrossRef bibliographic search returned {len(results)} results")
                return results
            except requests.exceptions.RequestException as e:
                wait_time = self.request_delay * (self.backoff_factor ** attempt) + 1
                logger.debug(f"CrossRef bib request failed: {e}. Retrying in {wait_time:.2f}s")
                time.sleep(wait_time)
        logger.warning(f"CrossRef bibliographic search failed after {self.max_retries} attempts")
        return []

    def _build_bibliographic_query(self, reference: Dict[str, Any]) -> str:
        """
        Best-effort raw-citation string for query.bibliographic. Prefers
        the original raw_text (what the PDF extractor pulled), then
        falls back to a synthesised "Authors. Title. Venue. Year." line.
        """
        raw = (reference.get('raw_text') or '').strip()
        if len(raw) >= 30:
            return raw
        bits = []
        authors = reference.get('authors') or []
        if isinstance(authors, str):
            bits.append(authors)
        elif isinstance(authors, list) and authors:
            bits.append(', '.join(str(a) for a in authors[:5]))
        if reference.get('title'):
            bits.append(str(reference['title']))
        if reference.get('venue'):
            bits.append(str(reference['venue']))
        if reference.get('year'):
            bits.append(str(reference['year']))
        return '. '.join(bits)

    def get_work_by_doi(self, doi: str) -> Optional[Dict[str, Any]]:
        from refchecker.utils.cache_utils import cached_api_response, cache_api_response
        hit = cached_api_response(getattr(self, 'cache_dir', None), 'crossref', 'get_by_doi', doi)
        if hit is not None:
            return _normalize_crossref_work(hit)
        result = self._get_work_by_doi_uncached(doi)
        cache_api_response(getattr(self, 'cache_dir', None), 'crossref', 'get_by_doi', doi, result)
        return _normalize_crossref_work(result)

    def _get_work_by_doi_uncached(self, doi: str) -> Optional[Dict[str, Any]]:
        # Clean DOI - remove any prefixes
        clean_doi = doi
        if doi.startswith('doi:'):
            clean_doi = doi[4:]
        if doi.startswith('https://doi.org/'):
            clean_doi = doi[16:]
        if doi.startswith('http://doi.org/'):
            clean_doi = doi[15:]
        
        endpoint = f"{self.base_url}/works/{clean_doi}"
        
        # Note: The individual DOI endpoint does not support the 'select' parameter
        # It returns all fields by default, which is what we want
        params = {}
        
        # Make the request with retries and backoff
        for attempt in range(self.max_retries):
            try:
                # Add delay to respect rate limits
                time.sleep(self.request_delay)
                
                response = requests.get(endpoint, headers=self.headers, params=params, timeout=30)
                
                # Check for rate limiting
                if response.status_code == 429:
                    retry_after = response.headers.get('Retry-After')
                    if retry_after:
                        wait_time = int(retry_after) + 1
                    else:
                        wait_time = self.request_delay * (self.backoff_factor ** attempt) + 1
                    
                    logger.debug(f"CrossRef rate limit exceeded. Retrying in {wait_time} seconds...")
                    time.sleep(wait_time)
                    continue
                
                # If not found, return None
                if response.status_code == 404:
                    logger.debug(f"Work with DOI {doi} not found in CrossRef")
                    return None
                
                # Check for other errors
                response.raise_for_status()
                
                # Parse the response
                data = response.json()
                work_data = data.get('message', {})
                logger.debug(f"Found work by DOI in CrossRef: {doi}")
                return work_data
                
            except requests.exceptions.RequestException as e:
                wait_time = self.request_delay * (self.backoff_factor ** attempt) + 1
                logger.warning(f"CrossRef request failed: {str(e)}. Retrying in {wait_time:.2f} seconds...")
                time.sleep(wait_time)
        
        # If we get here, all retries failed
        logger.error(f"Failed to get work by DOI from CrossRef after {self.max_retries} attempts")
        return None
    
    def compare_authors(self, cited_authors: List[str], crossref_authors: List[Dict[str, Any]]) -> Tuple[bool, str]:
        """
        Compare author lists to check if they match (delegates to shared utility)
        
        Args:
            cited_authors: List of author names as cited
            crossref_authors: List of author data from CrossRef
            
        Returns:
            Tuple of (match_result, error_message)
        """
        # Extract author names from CrossRef data for the shared utility
        author_dicts = []
        for author in crossref_authors:
            # CrossRef author format: {"given": "First", "family": "Last", "name": "Full Name"}
            name = None
            if 'name' in author:
                name = author['name']
            elif 'given' in author and 'family' in author:
                name = f"{author['given']} {author['family']}"
            elif 'family' in author:
                name = author['family']
            
            if name:
                author_dicts.append({'name': name})
        
        return compare_authors(cited_authors, author_dicts)
    
    def is_name_match(self, name1: str, name2: str) -> bool:
        """
        Check if two author names match, allowing for variations
        
        Args:
            name1: First author name (normalized)
            name2: Second author name (normalized)
            
        Returns:
            True if names match, False otherwise
        """
        # Exact match
        if name1 == name2:
            return True
        
        # If one is a substring of the other, consider it a match
        if name1 in name2 or name2 in name1:
            return True
        
        # Split into parts (first name, last name, etc.)
        parts1 = name1.split()
        parts2 = name2.split()
        
        if not parts1 or not parts2:
            return False
        
        # If either name has only one part, compare directly
        if len(parts1) == 1 or len(parts2) == 1:
            return parts1[-1] == parts2[-1]  # Compare last parts (last names)
        
        # Compare last names (last parts)
        if parts1[-1] != parts2[-1]:
            return False
        
        # Compare first initials
        if len(parts1[0]) > 0 and len(parts2[0]) > 0 and parts1[0][0] != parts2[0][0]:
            return False
        
        return True
    
    def extract_year_from_published(self, published: Dict[str, List[int]]) -> Optional[int]:
        """
        Extract year from CrossRef published date

        Args:
            published: Published date object from CrossRef

        Returns:
            Publication year or None
        """
        if not published:
            return None

        # CrossRef date format: {"date-parts": [[2017, 6, 12]]}
        date_parts = published.get('date-parts', [])
        if date_parts and len(date_parts) > 0 and len(date_parts[0]) > 0:
            return date_parts[0][0]  # First element is the year

        return None

    def extract_best_publication_year(self, work_data: Dict[str, Any]) -> Optional[int]:
        """
        Pick the most reliable publication year from a CrossRef work,
        preferring the official print publication date over later
        derived fields. CrossRef returns several date stamps and the
        verifier was sometimes picking up ``created`` (the date the
        DOI record was registered) instead of the actual publication
        year — producing bogus "Year mismatch" warnings.
        """
        if not work_data:
            return None
        for key in ('published-print', 'published-online', 'published', 'issued', 'created'):
            year = self.extract_year_from_published(work_data.get(key))
            if year:
                return year
        return None
    
    def extract_url_from_work(self, work_data: Dict[str, Any]) -> Optional[str]:
        """
        Extract the best URL from CrossRef work data
        
        Args:
            work_data: Work data from CrossRef
            
        Returns:
            Best available URL or None
        """
        # Priority order: Direct URL, DOI URL, Link URLs
        
        # Check for direct URL
        if work_data.get('URL'):
            logger.debug(f"Found direct URL: {work_data['URL']}")
            return work_data['URL']
        
        # Check for DOI
        doi = work_data.get('DOI')
        if doi:
            from refchecker.utils.doi_utils import construct_doi_url
            doi_url = construct_doi_url(doi)
            logger.debug(f"Generated DOI URL: {doi_url}")
            return doi_url
        
        # Check link arrays for URLs
        links = work_data.get('link', [])
        for link in links:
            if isinstance(link, dict) and link.get('URL'):
                logger.debug(f"Found link URL: {link['URL']}")
                return link['URL']
        
        logger.debug("No URL found in CrossRef work data")
        return None

    def _primary_page_confirms_cited_author(
        self,
        reference: Dict[str, Any],
        work_data: Dict[str, Any],
    ) -> bool:
        """Confirm a posted-content author from its canonical cited page."""
        if work_data.get('type') != 'posted-content':
            return False

        cited_url = str(reference.get('url') or reference.get('cited_url') or '').strip()
        cited_authors = reference.get('authors') or []
        if not cited_url or not isinstance(cited_authors, list) or len(cited_authors) != 1:
            return False

        canonical_urls = {
            str(link.get('URL', '')).strip().rstrip('/').lower()
            for link in work_data.get('link', [])
            if isinstance(link, dict) and link.get('URL')
        }
        if cited_url.rstrip('/').lower() not in canonical_urls:
            return False

        author = cited_authors[0]
        if isinstance(author, dict):
            author = author.get('name', '')
        author = str(author).strip()
        if not author:
            return False

        if ',' in author:
            surname = author.split(',', 1)[0]
        else:
            normalized = normalize_author_name(author)
            surname = normalized.split()[-1] if normalized else ''
        surname = re.sub(r'[^a-z0-9]+', '', surname.lower())
        if len(surname) < 4:
            return False

        try:
            response = requests.get(cited_url, headers=self.headers, timeout=10)
        except requests.RequestException:
            return False
        if response.status_code != 200:
            return False

        page_html = response.text or response.content.decode('utf-8', errors='ignore')
        mailto_values = re.findall(r'href=["\']mailto:([^"\']+)', page_html, re.IGNORECASE)
        if any(surname in re.sub(r'[^a-z0-9]+', '', value.lower()) for value in mailto_values):
            return True

        meta_authors = re.findall(
            r'<meta[^>]+name=["\']author["\'][^>]+content=["\']([^"\']+)',
            page_html,
            re.IGNORECASE,
        )
        return any(
            surname in re.sub(r'[^a-z0-9]+', '', value.lower())
            for value in meta_authors
        )
    
    def verify_reference(self, reference: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
        """
        Verify a reference using CrossRef
        
        Args:
            reference: Reference data dictionary
            
        Returns:
            Tuple of (verified_data, errors, url)
            - verified_data: Work data from CrossRef or None if not found
            - errors: List of error dictionaries
            - url: URL of the work if found, None otherwise
        """
        errors = []
        
        # Extract reference data
        title = reference.get('title', '')
        authors = reference.get('authors', [])
        year = reference.get('year', 0)
        url = reference.get('url', '')
        raw_text = reference.get('raw_text', '')
        
        # If we have a DOI, try to get the work directly
        doi = None
        if 'doi' in reference and reference['doi']:
            doi = reference['doi']
        elif url:
            doi = extract_doi_from_url(url)
        
        work_data = None
        
        if doi:
            # Try to get the work by DOI
            work_data = self.get_work_by_doi(doi)
            
            if work_data:
                logger.debug(f"Found work by DOI in CrossRef: {doi}")
            else:
                logger.debug(f"Could not find work with DOI in CrossRef: {doi}")
        
        # If we couldn't get the work by DOI, try searching by title
        if not work_data and title:
            # Clean up the title for search using centralized utility function
            cleaned_title = clean_title_for_search(title)
            
            # Search for the work
            search_results = self.search_works(cleaned_title, year)
            
            # Process search results for CrossRef format
            processed_results = []
            for result in search_results:
                # CrossRef title format: ["Title of the Paper"]
                result_titles = result.get('title', [])
                if result_titles:
                    result_title = result_titles[0] if isinstance(result_titles, list) else str(result_titles)
                    # Create a normalized result for the utility function
                    processed_result = dict(result)
                    processed_result['title'] = result_title
                    processed_result['publication_year'] = self.extract_best_publication_year(result)
                    processed_results.append(processed_result)
            
            if processed_results:
                best_match, best_score = find_best_match(processed_results, cleaned_title, year, authors)

                # Use match if score is good enough
                if best_match and best_score >= SIMILARITY_THRESHOLD:
                    work_data = best_match
                    logger.debug(f"Found work by title in CrossRef with score {best_score:.2f}: {cleaned_title}")
                else:
                    logger.debug(f"No good title match found in CrossRef (best score: {best_score:.2f})")
            else:
                logger.debug(f"No works found for title in CrossRef: {cleaned_title}")

        # Bibliographic-string fallback: when title-only search misses
        # (typically because the PDF extractor mangled the title or the
        # cited form differs heavily from the canonical), feed Crossref
        # the raw citation string. query.bibliographic is purpose-built
        # for unstructured bib lines and frequently recovers papers the
        # title path drops.
        if not work_data:
            bib_query = self._build_bibliographic_query(reference)
            if bib_query and len(bib_query) >= 20:
                logger.debug(f"Trying CrossRef bibliographic search: {bib_query[:80]}...")
                bib_results = self.search_works_bibliographic(bib_query, year)
                processed_bib = []
                for result in bib_results:
                    result_titles = result.get('title', [])
                    if not result_titles:
                        continue
                    result_title = result_titles[0] if isinstance(result_titles, list) else str(result_titles)
                    processed_result = dict(result)
                    processed_result['title'] = result_title
                    processed_result['publication_year'] = self.extract_best_publication_year(result)
                    processed_bib.append(processed_result)
                if processed_bib:
                    # When the title field is present we score against the
                    # clean Crossref title and demand the normal threshold.
                    # When title is missing entirely (extractor mangled it)
                    # we fall back to scoring the raw bib line against the
                    # Crossref title — an asymmetric comparison that won't
                    # clear 0.8, so use the same 0.5 floor the S2 author-
                    # fallback path uses.
                    if title:
                        cmp_title = clean_title_for_search(title)
                        threshold = SIMILARITY_THRESHOLD
                    else:
                        cmp_title = reference.get('raw_text') or ''
                        threshold = 0.5
                    best_match, best_score = find_best_match(processed_bib, cmp_title, year, authors)
                    if best_match and best_score >= threshold:
                        work_data = best_match
                        logger.debug(f"Found work via CrossRef bibliographic fallback (score {best_score:.2f})")

        # If we still couldn't find the work, return no verification
        if not work_data:
            logger.debug("Could not find matching work in CrossRef")
            return None, [], None

        work_data = _normalize_crossref_work(work_data)
        work_title = work_data.get('title', '')
        # CrossRef may keep the subtitle in a separate field
        subtitle = work_data.get('subtitle', '')
        if title and work_title and subtitle:
            full_title = f"{work_title.rstrip(': ')}: {subtitle}"
            if calculate_title_similarity(strip_latex_commands(title), full_title) >= SIMILARITY_THRESHOLD:
                work_title = work_data['title'] = full_title
        if title and work_title and compare_titles_with_latex_cleaning(title, work_title) < SIMILARITY_THRESHOLD:
            errors.append({
                'error_type': 'title',
                'error_details': format_title_mismatch(title, work_title),
                'ref_title_correct': work_title,
            })
        correct_author_names = [
            author.get('name') or ' '.join(
                part for part in (author.get('given'), author.get('family')) if part
            )
            for author in (work_data.get('author') or [])
        ]
        correct_author_names = [name for name in correct_author_names if name]
        work_venue = work_data.get('container-title', '')
        cited_venue = reference.get('venue') or reference.get('journal') or reference.get('booktitle') or ''
        if isinstance(cited_venue, str) and work_venue and (
            not cited_venue or are_venues_substantially_different(
                cited_venue, work_venue, paper_title=title,
            )
        ):
            errors.append(create_venue_warning(cited_venue, work_venue))
        
        # Verify authors
        if authors:
            crossref_authors = work_data.get('author') or []
            authors_match, author_error = self.compare_authors(authors, crossref_authors)
            
            if not authors_match:
                if self._primary_page_confirms_cited_author(reference, work_data):
                    logger.debug(
                        "CrossRef author metadata conflicts with the canonical posted-content page; "
                        "using primary-page author evidence"
                    )
                    authors_match = True

            if not authors_match:
                errors.append({
                    'error_type': 'author',
                    'error_details': author_error,
                    'ref_authors_correct': ', '.join(correct_author_names)
                })
        
        # Verify year — prefer print pub date over CrossRef record-
        # creation date so we don't flag bogus year mismatches against
        # the DOI registration year.
        work_year = self.extract_best_publication_year(work_data)
        if year and work_year and year != work_year:
            try:
                year_gap = abs(int(year) - int(work_year))
            except (TypeError, ValueError):
                year_gap = None
            publication_years = {
                self.extract_year_from_published(work_data.get(key))
                for key in ('published-print', 'published-online', 'published', 'issued')
            } - {None}
            exact_doi_match = bool(doi and work_data.get('DOI') and compare_dois(doi, work_data['DOI']))
            # For an exact DOI, accept actual online/print years, not an
            # unrelated preprint year or the DOI registration date.
            if exact_doi_match and publication_years and year_gap is not None:
                year_mismatch = int(year) not in publication_years
            else:
                year_mismatch = year_gap is None or year_gap > 1
            if year_mismatch:
                errors.append({
                    'warning_type': 'year',
                    'warning_details': format_year_mismatch(year, work_year),
                    'ref_year_correct': work_year
                })
        
        # Verify DOI
        work_doi = work_data.get('DOI')
        if doi and work_doi:
            # Compare DOIs using the proper comparison function
            from refchecker.utils.doi_utils import validate_doi_resolves
            if not compare_dois(doi, work_doi):
                # If cited DOI resolves, it's likely a valid alternate DOI (e.g., arXiv vs conference)
                # Treat as warning instead of error
                if validate_doi_resolves(doi):
                    errors.append({
                        'warning_type': 'doi',
                        'warning_details': format_doi_mismatch(doi, work_doi),
                        'ref_doi_correct': work_doi
                    })
                else:
                    errors.append({
                        'error_type': 'doi',
                        'error_details': format_doi_mismatch(doi, work_doi),
                        'ref_doi_correct': work_doi
                    })
        
        # Extract URL from work data
        work_url = self.extract_url_from_work(work_data)

        work_data.update({
            'year': work_year,
            'venue': work_venue,
            'authors': [{'name': name} for name in correct_author_names],
            'doi': work_doi,
            'url': work_url,
        })
        return work_data, errors, work_url

if __name__ == "__main__":
    # Example usage
    checker = CrossRefReferenceChecker(email="test@example.com")
    
    # Example reference
    reference = {
        'title': 'Attention is All You Need',
        'authors': ['Ashish Vaswani', 'Noam Shazeer'],
        'year': 2017,
        'doi': '10.5555/3295222.3295349',
        'raw_text': 'Vaswani, A., Shazeer, N., Parmar, N., Uszkoreit, J., Jones, L., Gomez, A. N., ... & Polosukhin, I. (2017). Attention is all you need. Advances in neural information processing systems, 30.'
    }
    
    # Verify the reference
    verified_data, errors, url = checker.verify_reference(reference)
    
    if verified_data:
        print(f"Found work: {verified_data.get('title', ['Unknown'])[0]}")
        print(f"DOI: {verified_data.get('DOI', 'None')}")
        print(f"URL: {url}")
        
        if errors:
            print("Errors found:")
            for error in errors:
                error_type = error.get('error_type') or error.get('warning_type')
                print(f"  - {error_type}: {error.get('error_details') or error.get('warning_details')}")
        else:
            print("No errors found")
    else:
        print("Could not find matching work")