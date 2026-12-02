import sqlite3

from transformers.transformer import Transformer, Producer


class CTRPCompoundProducer(Producer):

    variables = ['compound']

    def __init__(self):
        super().__init__(self.variables, definition_file='info/ctrp_compound_producer_info.json')

    def find_names(self, name):
        if self.has_prefix('pubchem', name):
            results = find_compound_by_cid(name)
        elif self.has_prefix('inchikey', name):
            results = find_compound_by_inchi_key(name)
        else:
            results = find_compound_by_name(name)
        return [self.add_prefix('pubchem', str(row['PUBCHEM_CID'])) for row in results if row['PUBCHEM_CID'] is not None]

    def create_element(self, pubchem_cid):
        results = find_compound_by_cid(pubchem_cid)
        if len(results) == 0:
            return None
        compound = results[0]
        return self.Element(
            id=self.add_prefix('pubchem', str(compound['PUBCHEM_CID'])),
            biolink_class=self.biolink_class(self.OUTPUT_CLASS),
            identifiers={
                "pubchem": self.add_prefix('pubchem', str(compound['PUBCHEM_CID'])),
                "smiles": compound['SMILES'],
                "inchi": compound['INCHI'],
                "inchikey": compound['INCHI_KEY'],
            },
            names_synonyms=[self.Names(
                name=compound['COMPOUND_NAME'],
                synonyms=[compound['BROAD_CPD_ID']]
            )]
        )


class CTRPTransformer(Transformer):

    variables = ['maximum FDR', 'disease context', 'limit']

    def __init__(self):
        super().__init__(self.variables, definition_file='info/ctrp_corr_expander_info.json')
        self.info.knowledge_map.nodes['SmallMolecule'].count = get_compound_count()

    def expand(self, collection, controls):
        fdr_threshold = float(controls['maximum FDR'])
        context = find_context(controls['disease context'])
        limit = controls['limit'] - 1
        if context is None:
            msg = "unknown disease context '" + controls['disease context'] + "'"
            return ({"status": 400, "title": "Bad Request", "detail": msg, "type": "about:blank"}, 400)
        cpd_list = []
        compounds = {}
        cpd_id_map = {}
        for compound in collection:
            compound.connections = []
            cpd_list.append(compound)
            if compound.identifiers is not None:
                ctrp_compound = self.find_compound(compound.identifiers)
                if len(ctrp_compound) > 0:
                    cpd_id = ctrp_compound[0]['CPD_ID']
                    compounds[cpd_id] = compound
                    cpd_id_map[compound.id] = cpd_id

        for compound in collection:
            if compound.id in cpd_id_map:
                cpd_id = cpd_id_map[compound.id]
                hits = find_correlated_compounds(cpd_id, context, fdr_threshold)
                if limit > 0 and limit < len(hits):
                    hits = hits[0:limit]
                for hit in hits:
                    hit_id = hit['CPD_ID_2']
                    connected_compound = compounds.get(hit_id)
                    if connected_compound is None:
                        connected_compound = self.get_compound(hit_id)
                        cpd_list.append(connected_compound)
                        compounds[hit_id] = connected_compound
                    connected_compound.connections.append(self.create_connection(compound.id, hit))

        return cpd_list

    def find_compound(self, identifiers):
        if 'pubchem' in identifiers and identifiers['pubchem'] is not None:
            return find_compound_by_cid(identifiers['pubchem'])
        if 'inchikey' in identifiers and identifiers['inchikey'] is not None:
            return find_compound_by_inchi_key(identifiers['inchikey'])
        return []

    def get_compound(self, cpd_id):
        compound = get_compound(cpd_id)[0]
        return self.Element(
            id=self.add_prefix('pubchem', str(compound['PUBCHEM_CID'])),
            biolink_class=self.biolink_class(self.OUTPUT_CLASS),
            identifiers={
                "pubchem": self.add_prefix('pubchem', str(compound['PUBCHEM_CID'])),
                "smiles": compound['SMILES'],
                "inchi": compound['INCHI'],
                "inchikey": compound['INCHI_KEY'],
            },
            names_synonyms=[self.Names(
                name=compound['COMPOUND_NAME'],
                synonyms=[compound['BROAD_CPD_ID']]
            )]
        )

    def create_connection(self, source_element_id, hit):
        connection = self.Connection(
            source_element_id=source_element_id,
            predicate=self.PREDICATE,
            inv_predicate=self.INVERSE_PREDICATE
        )
        connection.attributes.append(self.Attribute(
            name='biolink:knowledge_level',
            value=self.KNOWLEDGE_LEVEL,
            type='biolink:knowledge_level'
        ))
        connection.attributes.append(self.Attribute(
            name='biolink:agent_type',
            value=self.AGENT_TYPE,
            type='biolink:agent_type'
        ))
        primary_ks = self.Attribute(
            name='biolink:primary_knowledge_source',
            value='infores:ctrp',
            type='biolink:primary_knowledge_source',
            value_type='biolink:InformationResource'
        )
        primary_ks.attribute_source = 'infores:molepro'
        connection.attributes.append(primary_ks)
        connection.attributes.append(self.Attribute('correlation', hit['CORRELATION_VALUE']))
        connection.attributes.append(self.Attribute('z-score', hit['FISHER_Z']))
        connection.attributes.append(self.Attribute('FDR', hit['FDR']))
        connection.attributes.append(self.Attribute('sample size', hit['N_SAMPLES']))
        for pmid in ['26656090', '26482930', '23993102']:
            connection.attributes.append(self.Attribute(
                name='reference',
                value='PMID:' + pmid,
                type='biolink:publications',
                url='https://pubmed.ncbi.nlm.nih.gov/' + pmid
            ))
        return connection

connection = sqlite3.connect("data/CTRP.sqlite", check_same_thread=False)
connection.row_factory = sqlite3.Row


def get_compound(cpd_id):
    query = """
        SELECT CPD_ID, COMPOUND_NAME, BROAD_CPD_ID, PUBCHEM_CID, SMILES, INCHI, INCHI_KEY
        FROM COMPOUND
        WHERE CPD_ID = ?
    """
    cur = connection.cursor()
    cur.execute(query,(cpd_id,))
    return cur.fetchall()


def find_compound_by_cid(pubchem_cid):
    query = """
        SELECT CPD_ID, COMPOUND_NAME, BROAD_CPD_ID, PUBCHEM_CID, SMILES, INCHI, INCHI_KEY
        FROM COMPOUND
        WHERE PUBCHEM_CID = ?
    """
    cur = connection.cursor()
    cur.execute(query,(pubchem_cid,))
    return cur.fetchall()


def find_compound_by_inchi_key(inchi_key):
    query = """
        SELECT CPD_ID, COMPOUND_NAME, BROAD_CPD_ID, PUBCHEM_CID, SMILES, INCHI, INCHI_KEY
        FROM COMPOUND
        WHERE INCHI_KEY = ?
    """
    cur = connection.cursor()
    cur.execute(query,(inchi_key,))
    return cur.fetchall()


def find_compound_by_name(name):
    query = """
        SELECT CPD_ID, COMPOUND_NAME, BROAD_CPD_ID, PUBCHEM_CID, SMILES, INCHI, INCHI_KEY
        FROM COMPOUND
        WHERE COMPOUND_NAME = ? COLLATE NOCASE
           OR BROAD_CPD_ID = ?
    """
    cur = connection.cursor()
    cur.execute(query, (name, name))
    return cur.fetchall()


def find_context(context):
    query = """
        SELECT CONTEXT_ID
        FROM CONTEXT
        WHERE CONTEXT_NAME = ?
    """
    cur = connection.cursor()
    cur.execute(query,(context,))
    results = cur.fetchall()
    return results[0][0] if len(results) > 0 else None


def find_correlated_compounds(cpd_id, context, fdr_threshold):
    query = """
        SELECT CPD_ID_1, CPD_ID_2, CONTEXT_ID, N_SAMPLES, CORRELATION_VALUE, FISHER_Z, FDR
        FROM CORRELATION
        WHERE CPD_ID_1 = ? AND CONTEXT_ID = ? AND FDR < ?
        ORDER BY FDR
    """
    cur = connection.cursor()
    cur.execute(query,(cpd_id,context,fdr_threshold))
    return cur.fetchall()


def get_compound_count():
    query = "SELECT COUNT(DISTINCT CPD_ID_1) AS COUNT FROM CORRELATION"
    cur = connection.cursor()
    cur.execute(query)
    count = 0
    for row in cur.fetchall():
        count = row['COUNT']
    return count
