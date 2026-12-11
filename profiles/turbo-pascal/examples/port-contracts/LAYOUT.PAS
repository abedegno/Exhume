{ Synthetic layout contract: Turbo Pascal 5.5 and native Free Pascal TP mode. }
program Layout;
{$IFDEF FPC}{$MODE TP}{$ENDIF}
type
  TViews = packed record
    case Byte of
    0: (Counter: Byte; Items: array[1..5] of Byte);
    1: (Raw: array[0..5] of Byte)
  end;
  TDiskRecord = packed record
    Name: string[10];
    Kind: Byte;
    Health: Integer;
    Experience: LongInt;
    Views: TViews;
    SignedValue: ShortInt
  end;
var
  R: TDiskRecord;
  A: array[1..3,1..2] of Byte;
  F: file;
  N: Integer;
procedure Require(Condition: Boolean; Code: Integer);
begin
  if not Condition then Halt(Code)
end;
begin
  Require(SizeOf(Integer)=2,1);
  Require(SizeOf(LongInt)=4,2);
  Require(SizeOf(R.Name)=11,3);
  Require(SizeOf(TViews)=6,4);
  Require(SizeOf(TDiskRecord)=25,5);
  Require(Ofs(R.Health)-Ofs(R)=12,6);
  Require(Ofs(R.Experience)-Ofs(R)=14,7);
  Require(Ofs(R.Views)-Ofs(R)=18,8);
  Require(Ofs(A[1,2])-Ofs(A)=1,9);
  Require(Ofs(A[2,1])-Ofs(A)=2,10);
  FillChar(R,SizeOf(R),0);
  R.Name:='PASCAL';R.Kind:=7;R.Health:=-1234;
  R.Experience:=$01020304;R.Views.Counter:=99;
  for N:=1 to 5 do R.Views.Items[N]:=19+N;
  R.SignedValue:=-1;
  Require(R.Views.Raw[0]=99,11);
  Require(R.Views.Raw[5]=24,12);
  Assign(F,'LAYOUT.DAT');Rewrite(F,1);
  BlockWrite(F,R,SizeOf(R));Close(F)
end.
