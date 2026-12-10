*KEYWORD
$ 단계 8 Q1 판독기 fixture: hex8 1개(1줄 형식, PID 1) + tet10 1개(2카드 형식, PID 2)
*CONTROL_HOURGLASS
$#     ihq        qh
         5       0.1
*CONTROL_TERMINATION
$#  endtim
1.00000E-4
*PART
$#                                                                         title
HEX_BLOCK
$#     pid     secid       mid
         1         1         7
*PART
$#                                                                         title
TET_BLOCK
$#     pid     secid       mid
         2         2         7
*SECTION_SOLID
$#   secid    elform
         1         1
         2        16
*MAT_ELASTIC
$#     mid        ro         e        pr
         77.80000E-9  210000.0       0.3
*SET_PART_LIST
$#     sid
         5
$#    pid1      pid2
         1         2
*SET_NODE_LIST
$#     sid
         6
$#    nid1      nid2
        12        19
*SET_SEGMENT
$#     sid
         8
$#      n1        n2        n3        n4
         1         2         6         5
*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID
$#     cid                                                                 title
        41BLOCKS
$#   surfa     surfb  surfatyp  surfbtyp
         1         2         3         3
*NODE
$#   nid               x               y               z
       1          0.0000          0.0000          0.0000
       2          1.0000          0.0000          0.0000
       3          1.0000          1.0000          0.0000
       4          0.0000          1.0000          0.0000
       5          0.0000          0.0000          1.0000
       6          1.0000          0.0000          1.0000
       7          1.0000          1.0000          1.0000
       8          0.0000          1.0000          1.0000
      11          2.0000          0.0000          0.0000
      12          3.0000          0.0000          0.0000
      13          2.0000          1.0000          0.0000
      14          2.0000          0.0000          1.0000
      15          2.5000          0.0000          0.0000
      16          2.5000          0.5000          0.0000
      17          2.0000          0.5000          0.0000
      18          2.0000          0.0000          0.5000
      19          2.5000          0.0000          0.5000
      20          2.0000          0.5000          0.5000
*ELEMENT_SOLID
$#   eid     pid      n1      n2      n3      n4      n5      n6      n7      n8
     100       1       1       2       3       4       5       6       7       8
*ELEMENT_SOLID
$#   eid     pid
$#    n1      n2      n3      n4      n5      n6      n7      n8      n9     n10
     200       2
      11      12      13      14      15      16      17      18      19      20
*END
