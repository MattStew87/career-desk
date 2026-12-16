"""Local search only. A similarity score can select evidence, never authorize an answer."""
import functools
import logging
import re
import sqlite3
import sys
from pathlib import Path

TOPICS = {
    'relocation': r'\b(relocat\w*|moving|move to|commut\w*|hybrid|on[- ]?site|in[- ]office|office attendance)\b',
    'prior_work': r'\b(previously|ever|former|before|previous)\b.{0,70}\b(worked|employ\w*|consult\w*|contractor)\b|\bworked (at|for)\b',
    'citizenship':r'\b(citizen\w*|nationality|nationalities)\b',
    'permanent_residence':r'\bpermanent (?:residency|resident|residence)\b',
    'work_rights': r'\b(sponsor\w*|visa|work permit|legally (eligible|authorized))\b',
    'tenure': r'\b(years?|months?|how long|duration)\b',
    'pay': r'\b(compensation|salary|pay|remuneration)\b',
    'availability': r'\b(start date|notice period|available to start|join us)\b',
    'consent': r'\b(consent|nda|agree|recording|authorize us|waive)\b',
    'data_platform': r'\b(etl|elt|pipelines?|ingestion|warehous\w*|data engineering)\b',
    'operations': r'\b(incident\w*|monitoring|observability|on.call|outages?)\b',
}


def tags(text):
    return sorted(k for k,p in TOPICS.items() if re.search(p,text,re.I))


@functools.lru_cache(maxsize=1)
def model():
    root=Path(sys.prefix)/'answer-model'
    if not (root/'model_quantized.onnx').exists():return None
    import onnxruntime as ort
    from tokenizers import Tokenizer
    tokenizer=Tokenizer.from_file(str(root/'tokenizer.json'))
    tokenizer.enable_truncation(max_length=256)
    tokenizer.enable_padding()
    opts=ort.SessionOptions()
    opts.intra_op_num_threads=2
    return tokenizer,ort.InferenceSession(str(root/'model_quantized.onnx'),opts,providers=['CPUExecutionProvider'])


@functools.lru_cache(maxsize=1024)
def vector(text):
    import numpy as np
    tok,session=model()
    row=tok.encode(text)
    args={key:np.asarray([value],dtype=np.int64) for key,value in
          [('input_ids',row.ids),('attention_mask',row.attention_mask),('token_type_ids',row.type_ids)]}
    hidden=session.run(None,{i.name:args[i.name] for i in session.get_inputs()})[0]
    embedding=hidden[0].mean(axis=0)
    return embedding/max(float(np.linalg.norm(embedding)),1e-9)


@functools.lru_cache(maxsize=4)
def fulltext(texts):
    db=sqlite3.connect(':memory:',check_same_thread=False)
    db.execute("CREATE VIRTUAL TABLE docs USING fts5(body, tokenize='porter unicode61')")
    db.executemany('INSERT INTO docs(rowid,body) VALUES(?,?)',enumerate(texts,1))
    return db


def rank(query,facts,lexical,words):
    texts=tuple(f['text'] for f in facts)
    expression=' OR '.join('"'+t+'"' for t in sorted(words)[:48] if re.search('[a-z0-9]',t))
    hits={}
    if expression:
        try:
            hits={row[0]-1:i for i,row in enumerate(fulltext(texts).execute(
                'SELECT rowid FROM docs WHERE docs MATCH ? ORDER BY rank LIMIT 32',(expression,)))}
        except sqlite3.OperationalError:
            logging.getLogger(__name__).warning('Full text search unavailable')
    sims={}
    try:
        if query.strip() and model():
            q=vector(query[:2000])
            sims={i:float(q@vector(t)) for i,t in enumerate(texts)}
    except Exception as exc:
        logging.getLogger(__name__).warning('Local encoder unavailable (%s)',type(exc).__name__)
    topics=set(tags(query))
    def score(i):
        text=texts[i]
        question=text.split('\nAnswer:')[0]
        common=topics.intersection(tags(question))
        exact=question.strip().casefold()==query.strip().casefold()
        rule=('prior_work' in common and 'other than' in question.lower() or
              'relocation' in common and 'outside' in question.lower() and 'remote' in question.lower())
        sim=sims.get(i,0)
        if not (exact or common or lexical[i] or i in hits or sim>=.47):return 0
        return (1000*exact+300*rule+20*len(common)+min(65,lexical[i])+
                (35/(1+hits[i]/5) if i in hits else 0)+80*max(0,sim-.25))
    return sorted(((score(i),i,f) for i,f in enumerate(facts)),key=lambda x:(-x[0],x[1]))
