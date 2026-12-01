"""Controlled evidence parser inputs. This audit does not run inference or store lab samples."""
import json
from unittest.mock import patch
from scripts import validation_evidence as e

base={'evidence_class':'response_name_checked_local','simulated':False,'provider':'local','model':e.MODEL,'mode':'tasks'}
def report(count):
    return dict(base,levels=[{'cases':[{'case':k,'status':'completed','correct':True,'calls':count,'uncertain_calls':0,'cost_usd':0} for k in ('arithmetic','hebrew','extraction','order')]}])
def probe(data,pins=('a','a')):
    with patch.object(e,'installed_model_digest',side_effect=['sha256:'+c*64 for c in pins]),patch.object(e,'run_gate',return_value=(0,json.dumps(data).encode())):
        try:
            row=e.measure('real-model',run_local_model=True)
        except Exception as err:
            return {'exception':type(err).__name__}
        return {k:row[k] for k in ('status','reason','counts') if k in row}
print(json.dumps({'zero_calls':probe(report(0)), 'fractional_calls':probe(report(.5)), 'missing_toplevel_fields':probe({}), 'changed_digest':probe(report(2),('a','b')), 'nonobject':probe([])}))
