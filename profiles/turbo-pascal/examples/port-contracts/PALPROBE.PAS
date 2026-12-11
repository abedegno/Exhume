{ SPDX-License-Identifier: MIT }
{ Turbo Pascal 5.5 / EGAVGA.BGI palette oracle. Mount the compiler as T:. }
program PaletteProbe;
uses Dos, Graph;
var D,M,N,A: Integer; R: Registers; F: Text;
begin
  D:=3;M:=0;InitGraph(D,M,'T:\');
  if GraphResult<>grOk then Halt(1);
  Assign(F,'PALETTE.CSV');Rewrite(F);
  FillChar(R,SizeOf(R),0);R.AX:=$0F00;Intr($10,R);
  Writeln(F,'mode,',R.AL);
  Writeln(F,'input,attribute,red,green,blue');
  for N:=0 to 63 do begin
    SetPalette(0,N);
    FillChar(R,SizeOf(R),0);R.AX:=$1007;R.BL:=0;Intr($10,R);A:=R.BH;
    FillChar(R,SizeOf(R),0);R.AX:=$1015;R.BX:=A;Intr($10,R);
    Writeln(F,N,',',A,',',R.DH,',',R.CH,',',R.CL);
  end;
  Close(F);CloseGraph;
end.
