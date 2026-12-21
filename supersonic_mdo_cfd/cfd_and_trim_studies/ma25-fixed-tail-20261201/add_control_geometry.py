from pathlib import Path
p=Path('geometry_build.py')
s=p.read_text(encoding='utf-8-sig')
s=s.replace('    reflex: float = 0.','    reflex: float = 0.\n    ruddervator_deg: float = 0.')
s=s.replace('        angle = np.radians(self.incidence_deg)', '''        # Hinge at 70% chord; blend at the spanwise ends.
        if self.ruddervator_deg:
            u = np.linspace(0., 1., x.shape[1])
            blend = np.clip(np.minimum(u-.17,.94-u)/.08,0.,1.)
            flap = np.radians(self.ruddervator_deg)*blend[None,:,None]*(xi>=.70)
            hinge = .45*chord
            n_h = np.interp(.70,xi[0,0],n[0,0]/chord[0,0])*chord
            x, n = hinge+(x-hinge)*np.cos(flap)-(n-n_h)*np.sin(flap), n_h+(x-hinge)*np.sin(flap)+(n-n_h)*np.cos(flap)
        angle = np.radians(self.incidence_deg)''')
s=s.replace("d['incidence'], d['reflex'])","d['incidence'], d['reflex'], d.get('tail_deflection',0.))")
s=s.replace("'candidate', 'alternative'))","'candidate', 'alternative', 'tail-up'))")
s=s.replace("    params = json.loads((HERE/'screen.json').read_text())[args.variant] if args.variant != 'without-tail' else None","    key = 'candidate' if args.variant == 'tail-up' else args.variant\n    params = json.loads((HERE/'screen.json').read_text())[key] if key != 'without-tail' else None\n    if args.variant == 'tail-up':\n        params['tail_deflection'] = 8.")
p.write_text(s,encoding='utf-8')
p=Path('pressure_check.py')
s=p.read_text(encoding='utf-8-sig').replace("'candidate', 'alternative'))","'candidate', 'alternative', 'tail-up'))")
p.write_text(s,encoding='utf-8')
