from collections import Counter, defaultdict
from .contracts import Candidate, bm25, content, rank_fuse, reachable, text_counts
from ..mobility_brief.contracts import finite
from ..mobility_brief.service import eligible_terms


def universe(view, request, groups):
    for entry in view.records:
        if entry['kind'] != 'shuttle' or not reachable(entry, request) or entry['id'] in view.masked:
            continue
        allowed = entry.get('groups', ())
        if allowed and not set(allowed).intersection(groups):
            continue
        yield entry


def query_terms(request):
    included, excluded = eligible_terms(request)
    include = set(text_counts(' '.join(included)))
    exclude = set(text_counts(' '.join(excluded)))
    return include - exclude, exclude


def postings(entries, banned):
    by_id = {}
    keyword_index = defaultdict(dict)
    lengths = {}
    for entry in entries:
        counts = text_counts(content(entry))
        if banned & counts.keys():
            continue
        identity = entry['id']
        by_id[identity] = entry
        lengths[identity] = sum(counts.values())
        for word, count in counts.items():
            keyword_index[word][identity] = count
    return by_id, keyword_index, lengths


def lexical(entries, query, banned):
    index, inverted, lengths = postings(entries, banned)
    if not query or not lengths:
        return []
    mean_length = sum(lengths.values()) / len(lengths)
    frequencies = {term: len(inverted.get(term, {})) for term in query}
    matches = defaultdict(set)
    for term in query:
        for identity in inverted.get(term, {}):
            matches[identity].add(term)
    result = []
    for identity, on in matches.items():
        bag = text_counts(content(index[identity]))
        score = bm25(sorted(on), bag, frequencies, len(lengths), mean_length)
        result.append(Candidate(index[identity], score, ('postings',), frozenset(on)))
    return sorted(result, key=lambda hit: (-hit.strength, hit.identity))


def fuse(lists):
    # Preserve rank rather than combining incompatible scores.
    details = {hit.identity: hit.row for hits in lists.values() for hit in hits}
    evidence = defaultdict(set)
    for hits in lists.values():
        for hit in hits:
            evidence[hit.identity].update(hit.terms)
    fused = rank_fuse({source: (hit.identity for hit in hits) for source, hits in lists.items()})
    return sorted((Candidate(details[identity], score, channels, frozenset(evidence[identity]))
                   for identity, (score, channels) in fused.items()), key=lambda x: (-x.strength, x.identity))


def retrieve(view, request, groups):
    query, banned = query_terms(request)
    catalog = [row for row in universe(view, request, groups) if not banned.intersection(text_counts(content(row)))]
    physical = []
    popularity = []
    for route in catalog:
        attributes = route.get('attributes', {})
        stop = attributes.get('stop')
        origin = request.facts.get('stop')
        distance = None
        if origin and stop == origin:
            distance = 0
        elif origin and isinstance(attributes.get('walk_from'), dict):
            distance = finite(attributes['walk_from'].get(origin))
        if distance is not None and 0 <= distance <= request.facts.get('max_walk', 200):
            physical.append(Candidate(route, 1 / (1 + distance), ('walk',), frozenset()))
        ridership = finite(attributes.get('validated_boardings'))
        if ridership and ridership > 0 and distance is not None:
            popularity.append(Candidate(route, ridership, ('boardings',), frozenset()))
    return fuse({'stop-and-walk': sorted(physical, key=lambda hit: (-hit.strength, hit.identity)),
                 'boarding-history': sorted(popularity, key=lambda hit: (-hit.strength, hit.identity)),
                 'service-signage': lexical(catalog, query, banned)}), {'in_scope': len(catalog)}


def recall_channel_receipt(candidates, view):
    sources = Counter()
    admission_pairs = set()
    for hit in candidates:
        for channel in hit.channels:
            channel_key = (hit.identity, channel)
            if channel_key in admission_pairs:
                continue
            admission_pairs.add(channel_key)
            sources[channel] += 1
    facets = {}
    for hit in candidates:
        attributes = hit.row.get('attributes', {})
        target_stop = attributes.get('stop')
        if isinstance(target_stop, str):
            facets.setdefault('stop', set()).add(target_stop)
        terminal_side = attributes.get('wing')
        if isinstance(terminal_side, str):
            facets.setdefault('wing', set()).add(terminal_side)
    return {'view_generation':view.generation, 'source_counts':dict(sorted(sources.items())),
            'facet_cardinality':{key:len(values) for key,values in sorted(facets.items())}}
