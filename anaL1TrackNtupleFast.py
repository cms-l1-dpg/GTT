"""
RDataFrame version of anaL1TrackNtuple.py (version with tracks, TP efficiency,
PV, MET and jets).

Produces the same histograms (names, binning, write order) as the original,
but the event loop runs in compiled C++ (JIT), reads only the branches it
needs, and can use all CPU cores.

Usage:
    python3 anaL1TrackNtupleFast.py --i ntuple1.root [ntuple2.root ...] --o out.root
           [--threads N] [--max-events N]
"""
import argparse
import ROOT

ROOT.gROOT.SetBatch(True)

parser = argparse.ArgumentParser(description='Analyses L1TrackNtuples and produces some performance plots')
parser.add_argument('--i', nargs='+', help='Input file(s); wildcards like "dir/*.root" are fine', required=True)
parser.add_argument('--o', help='Output Filename', required=True)
parser.add_argument('--threads', type=int, default=0,
                    help='0 = use all cores (default), 1 = single-threaded, N = N threads')
parser.add_argument('--max-events', type=int, default=-1,
                    help='Only process the first N events (forces single-threaded)')
args = parser.parse_args()

print("Reading Input: ", args.i)
print("Saving Output: ", args.o)

# ---------------------------------------------------------------------------
# Settings (same as the original)
# ---------------------------------------------------------------------------
dRCut = 0.4           # NB: used as a |delta eta| cut, as in the original
JetThreshold = 50.0   # TkJet counts as "passed" above this pT
GoodVtxCut = 0.5      # cm

# ---------------------------------------------------------------------------
# C++ helpers (compiled once by ROOT's JIT)
# ---------------------------------------------------------------------------
ROOT.gInterpreter.Declare(r"""
#include <cmath>
#include "ROOT/RVec.hxx"

namespace ana {
using ROOT::RVec;

// |sum of pT vectors| of the selected entries (selection = mask)
template <typename P, typename F, typename M>
double vecSumPt(const RVec<P>& pt, const RVec<F>& phi, const RVec<M>& sel) {
    double px = 0., py = 0.;
    for (size_t i = 0; i < pt.size(); ++i) {
        if (!sel[i]) continue;
        px += double(pt[i]) * std::cos(double(phi[i]));
        py += double(pt[i]) * std::sin(double(phi[i]));
    }
    return std::sqrt(px * px + py * py);
}

// For each gen jet: highest pT of the TkJets with |deta| < dR, |eta| < 2.4 and
// pT > thr. Returns 0 when nothing matches (thr > 0, so 0 means "not found").
template <typename GE, typename TE, typename TP>
RVec<double> matchMaxPt(const RVec<GE>& genEta, const RVec<TE>& tkEta,
                        const RVec<TP>& tkPt, double dR, double thr) {
    RVec<double> out(genEta.size(), 0.);
    for (size_t g = 0; g < genEta.size(); ++g) {
        for (size_t t = 0; t < tkEta.size(); ++t) {
            if (std::abs(genEta[g] - tkEta[t]) < dR && std::abs(tkEta[t]) < 2.4 &&
                tkPt[t] > thr && tkPt[t] > out[g])
                out[g] = tkPt[t];
        }
    }
    return out;
}
}  // namespace ana
""")

if args.max_events > 0:
    args.threads = 1  # Range() is only allowed single-threaded
if args.threads != 1:
    ROOT.EnableImplicitMT(args.threads)  # 0 -> all available cores

df = ROOT.RDataFrame("L1TrackNtuple/eventTree", args.i)
if args.max_events > 0:
    df = df.Range(args.max_events)

# ---------------------------------------------------------------------------
# Derived columns
# ---------------------------------------------------------------------------
# TP selection shared by the efficiency and TkMET blocks (differ only in |z0| cut)
tpBase = "tp_eventid == 0 && tp_charge != 0 && abs(tp_eta) <= 2.4 && tp_pt >= 2.0 && tp_nstub >= 4"
tpMatched = "tp_nmatch >= 1 && matchtrk_pt >= 0.0"

df = (df
      # Track efficiency (|z0| <= 20)
      .Define("tpEffSel",     tpBase + " && abs(tp_z0) <= 20")
      .Define("tpEffMatch",   "tpEffSel && " + tpMatched)
      .Define("tpEffPt",      "tp_pt[tpEffSel]")
      .Define("tpEffEta",     "tp_eta[tpEffSel]")
      .Define("tpEffPhi",     "tp_phi[tpEffSel]")
      .Define("tpEffMPt",     "tp_pt[tpEffMatch]")
      .Define("tpEffMEta",    "tp_eta[tpEffMatch]")
      .Define("tpEffMPhi",    "tp_phi[tpEffMatch]")
      # Primary vertex
      .Define("pvMC0",        "pv_MC[0]")
      .Define("pvReco0",      "pv_L1reco[0]")
      .Define("pvEmu0",       "pv_L1reco_emu[0]")
      .Define("pvResVal",     "pvMC0 - pvReco0")
      .Define("pvResEmuVal",  "pvMC0 - pvEmu0")
      # TkMET from TPs (|z0| <= 15)
      .Define("tpMETSel",     tpBase + " && abs(tp_z0) <= 15")
      .Define("tpMETMatch",   "tpMETSel && " + tpMatched)
      .Define("tpMETPtV",     "tp_pt[tpMETSel]")
      .Define("tpMETEtaV",    "tp_eta[tpMETSel]")
      .Define("tpMETMPtV",    "tp_pt[tpMETMatch]")
      .Define("tpMETMEtaV",   "tp_eta[tpMETMatch]")
      .Define("tpTrueTkMET",  "ana::vecSumPt(tp_pt, tp_phi, tpMETSel)")
      # Gen jets in |eta| <= 2.4 and their matched TkJets
      .Define("gjSel",        "abs(genjet_eta) <= 2.4")
      .Define("gjPt",         "genjet_pt[gjSel]")
      .Define("gjEta",        "genjet_eta[gjSel]")
      .Define("gjBarrel",     "abs(gjEta) < 1.5")
      .Define("gjPtB",        "gjPt[gjBarrel]")
      .Define("gjPtE",        "gjPt[!gjBarrel]")
      .Define("emuMax",       "ana::matchMaxPt(gjEta, trkjetem_eta, trkjetem_pt, {}, {})".format(dRCut, JetThreshold))
      .Define("simMax",       "ana::matchMaxPt(gjEta, trkjet_eta, trkjet_pt, {}, {})".format(dRCut, JetThreshold))
      .Define("emuFound",     "emuMax > 0")
      .Define("simFound",     "simMax > 0")
      .Define("gjPassEmu",    "gjPt[emuFound]")
      .Define("gjPassEmuB",   "gjPt[emuFound && gjBarrel]")
      .Define("gjPassEmuE",   "gjPt[emuFound && !gjBarrel]")
      .Define("gjPass",       "gjPt[simFound]")
      .Define("gjPassB",      "gjPt[simFound && gjBarrel]")
      .Define("gjPassE",      "gjPt[simFound && !gjBarrel]")
      .Define("emuMatchedPt", "emuMax[emuFound]")
      .Define("simMatchedPt", "simMax[simFound]")
      .Define("emuPull",      "gjPassEmu - emuMatchedPt")
      .Define("simPull",      "gjPass - simMatchedPt")
      )

# ---------------------------------------------------------------------------
# Book everything first (lazy); the single event loop runs when the first
# result is accessed. Histo1D on a vector column fills every element.
# ---------------------------------------------------------------------------
H = {}  # name -> RResultPtr, in output order
def h1(name, nb, lo, hi, col, node=None):
    H[name] = (node or df).Histo1D((name, name, nb, lo, hi), col)
def h2(name, nbx, xlo, xhi, nby, ylo, yhi, colx, coly):
    H[name] = df.Histo2D((name, name, nbx, xlo, xhi, nby, ylo, yhi), colx, coly)

# GEN
h1("genPt",  500,    0.0, 500.0, "gen_pt")
h1("genPhi",  80,   -4.0,   4.0, "gen_phi")
h1("genPID", 1000, -500.0, 500.0, "gen_pdgid")

# Tracks
h1("trackPt",   500,   0.0, 500.0, "trk_pt")
h1("trackEta",  100,  -5.0,   5.0, "trk_eta")
h1("trackPhi",   80,  -4.0,   4.0, "trk_phi")
h1("trackChi2", 100,   0.0, 100.0, "trk_chi2")
h1("trackMVA",  100,   0.0,   1.0, "trk_MVA1")
h1("trackFake",   3,   0.0,   3.0, "trk_fake")
h1("trackz0",    60, -30.0,  30.0, "trk_z0")
h1("tpPt",         500,  0.0, 500.0, "tpEffPt")
h1("tpEta",        100, -5.0,   5.0, "tpEffEta")
h1("tpPhi",         80, -4.0,   4.0, "tpEffPhi")
h1("tpMatchedPt",  500,  0.0, 500.0, "tpEffMPt")
h1("tpMatchedEta", 100, -5.0,   5.0, "tpEffMEta")
h1("tpMatchedPhi",  80, -4.0,   4.0, "tpEffMPhi")

# PV
h1("pvReco",    256, -20.0, 20.0, "pvReco0")
h1("pvMC",      256, -20.0, 20.0, "pvMC0")
h1("pvRes",    1024, -20.0, 20.0, "pvResVal")
h1("pvResEmu", 1024, -20.0, 20.0, "pvResEmuVal")

# MET
h1("tpMETEta",         100, -5.0,    5.0, "tpMETEtaV")
h1("tpMETPt",         1000,  0.0, 1000.0, "tpMETPtV")
h1("tpMETMatchedEta",  100, -5.0,    5.0, "tpMETMEtaV")
h1("tpMETMatchedPt",  1000,  0.0, 1000.0, "tpMETMPtV")
h1("denMET",          1000,  0.0, 1000.0, "trueMET")
h1("numMET",          1000,  0.0, 1000.0, "trueMET", df.Filter("trkMETEmu > 100.0"))
metResNode = df.Filter("tpTrueTkMET > 0").Define("metResVal", "(trkMETEmu - tpTrueTkMET) / tpTrueTkMET")
h1("METRes",          1000, -2.0,   48.0, "metResVal", metResNode)

# Jets
h1("genJetPt",           1000, 0.0, 1000.0, "gjPt")
h1("genJetPtB",          1000, 0.0, 1000.0, "gjPtB")
h1("genJetPtE",          1000, 0.0, 1000.0, "gjPtE")
h1("genJetPassedPt",     1000, 0.0, 1000.0, "gjPass")
h1("genJetPassedPtB",    1000, 0.0, 1000.0, "gjPassB")
h1("genJetPassedPtE",    1000, 0.0, 1000.0, "gjPassE")
h1("genJetPassedEmuPt",  1000, 0.0, 1000.0, "gjPassEmu")
h1("genJetPassedEmuPtB", 1000, 0.0, 1000.0, "gjPassEmuB")
h1("genJetPassedEmuPtE", 1000, 0.0, 1000.0, "gjPassEmuE")
h1("tkJetPt",            1000, 0.0, 1000.0, "trkjet_pt")
h1("tkJetEmuPt",         1000, 0.0, 1000.0, "trkjetem_pt")
h2("tkJetPtvsGenPt",    1000, 0.0, 1000.0, 1000, 0.0, 1000.0, "gjPass", "simMatchedPt")
h2("tkJetEmuPtvsGenPt", 1000, 0.0, 1000.0, 1000, 0.0, 1000.0, "gjPassEmu", "emuMatchedPt")
h1("tkJetEmuPull",        500, -250.0, 250.0, "emuPull")
h1("tkJetPull",           500, -250.0, 250.0, "simPull")

nEvents   = df.Count()
nGoodVtx  = df.Filter("std::abs(pvResEmuVal) < {}".format(GoodVtxCut)).Count()
nZeroTkMET = df.Filter("tpTrueTkMET <= 0").Count()

# ---------------------------------------------------------------------------
# Run (once) and write
# ---------------------------------------------------------------------------
n = nEvents.GetValue()
g = nGoodVtx.GetValue()
print("Event loop ran {} time(s)".format(df.GetNRuns()))
print("Number Reco Vtx ({}) within {}cm of MC Vtx ({}) = {}".format(
    g, GoodVtxCut, n, g / n if n else float('nan')))
print("Events with no selected TPs for TkMET (skipped in METRes): {}".format(nZeroTkMET.GetValue()))

outputFile = ROOT.TFile(args.o, 'RECREATE')
outputFile.cd()
for name, h in H.items():
    h.GetValue().Write()
outputFile.Close()
