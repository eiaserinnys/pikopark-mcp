// Decompile every function in a class's vftable (found via the RTTI symbols Ghidra creates).
// args: <ClassName> <outFile> [maxSlots]
import ghidra.app.script.GhidraScript;
import ghidra.app.decompiler.*;
import ghidra.program.model.address.*;
import ghidra.program.model.listing.*;
import ghidra.program.model.symbol.*;
import java.io.*;
import java.util.*;

public class DumpClass extends GhidraScript {
    @Override
    public void run() throws Exception {
        String[] a = getScriptArgs();
        String cls = a[0];
        PrintWriter out = new PrintWriter(new FileWriter(a[1]));
        int max = a.length > 2 ? Integer.parseInt(a[2]) : 64;
        SymbolTable st = currentProgram.getSymbolTable();
        Address vft = null;
        for (Symbol s : st.getSymbols("vftable")) {
            String ns = s.getParentNamespace().getName(true);
            if (ns.equals(cls) || ns.endsWith("::" + cls)) { vft = s.getAddress(); out.println("// vftable " + ns + " @ " + vft); break; }
        }
        if (vft == null) { out.println("vftable not found for " + cls); out.close(); return; }
        DecompInterface d = new DecompInterface();
        d.openProgram(currentProgram);
        Listing listing = currentProgram.getListing();
        long imageBase = currentProgram.getImageBase().getOffset();
        for (int i = 0; i < max; i++) {
            Address slot = vft.add(i * 8L);
            if (i > 0 && st.getPrimarySymbol(slot) != null && st.getPrimarySymbol(slot).getName().contains("meta")) break;
            long ptr = currentProgram.getMemory().getLong(slot);
            Address fa = toAddr(ptr);
            Function f = getFunctionAt(fa);
            if (f == null) { if (getMemoryBlock(fa) == null || !getMemoryBlock(fa).isExecute()) break; f = createFunction(fa, null); if (f == null) break; }
            out.println("\n// ===== slot " + i + " @ " + fa + " (rva 0x" + Long.toHexString(ptr - imageBase) + ") " + f.getName(true));
            DecompileResults r = d.decompileFunction(f, 60, monitor);
            out.println(r.decompileCompleted() ? r.getDecompiledFunction().getC() : "// decompile failed: " + r.getErrorMessage());
        }
        out.close();
    }
}
