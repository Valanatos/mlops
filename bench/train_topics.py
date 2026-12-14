"""CPU-only E5 embeddings + L2 regularized binary logistic regression. No remote model."""
from pathlib import Path
import hashlib,json,os,time
from collections import Counter
import numpy as np
from nimbus.search import encode
from nimbus.core import mock
from .topics import dataset

def fit(x,y):
    # Full-batch Adam. The center is folded into the exported bias.
    mean=x.mean(axis=0)
    z=np.column_stack([x-mean,np.ones(len(y))])
    w=np.zeros(z.shape[1])
    first=np.zeros_like(w)
    second=first.copy()
    for i in range(1,501):
        pred=1/(1+np.exp(-z@w))
        grad=z.T@(pred-y)/len(y)
        grad[:-1]+=0.00015*w[:-1]
        first=.9*first+.1*grad
        second=.999*second+.001*grad**2
        w-=.1*first/(1-.9**i)/(np.sqrt(second/(1-.999**i))+1.e-8)
    return w[:-1],w[-1]-mean@w[:-1]

def main():
    if mock:raise RuntimeError("real E5 required")
    out=Path("artifacts")/os.environ["RUN_ID"]/"protection"
    out.mkdir(exist_ok=True,parents=True)
    if (out/"topic.json").exists():raise FileExistsError("use a fresh RUN_ID")
    rows=list(dataset())
    corpus="".join(json.dumps(r,sort_keys=True,ensure_ascii=False)+"\n" for r in rows)
    # No holdout features, labels or scores are used for fitting or calibration.
    examples=[r for r in rows if r["split"]!="test"]
    print(Counter(r["split"] for r in rows),flush=True)
    x=[]
    for i,r in enumerate(examples):
        x.append(json.loads(encode(r["text"],True)))
        if i%300==0:print("encoded",i,flush=True)
    x=np.array(x)
    y=np.array([r["topic"] for r in examples])
    train=np.array([r["split"]=="train" for r in examples])
    weights,bias=fit(x[train],y[train])
    proba=1/(1+np.exp(-(x[~train]@weights+bias)))
    truth=y[~train].astype(bool)
    def loss(a):
        return 2*((proba[truth]<a).mean())+(proba[~truth]>=a).mean(),abs(.5-a)
    threshold=float(min(np.arange(.20,.81,.01),key=loss))
    model=dict(version="e5-topic-1",encoder=json.loads(Path("config/models.json").read_text())["e5"]["revision"],
        sha256=hashlib.sha256(corpus.encode()).hexdigest(),split=dict(Counter(r["split"] for r in rows)),
        weights=weights.round(9).tolist(),bias=round(float(bias),9),accept=round(threshold,3),
        reject=round(max(.05,threshold-.15),3),calibration=dict(false_negative=int((proba[truth]<threshold).sum()),
            false_positive=int((proba[~truth]>=threshold).sum()),n=int(len(truth))))
    print({k:v for k,v in model.items() if k!="weights"})
    (out/"topic.json").write_text(json.dumps(model,sort_keys=True,indent=2)+"\n")
    (out/"calibration.jsonl").write_text("".join(json.dumps(dict(r,score=round(float(v),6)),ensure_ascii=False)+"\n"
        for r,v in zip([r for r in examples if r["split"]=="calibration"],proba)))
if __name__=="__main__":main()
