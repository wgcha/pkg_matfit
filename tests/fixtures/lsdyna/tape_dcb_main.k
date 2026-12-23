*KEYWORD
*TITLE
matfit tape dcb
$# units: ton-mm-s-N-MPa
*CONTROL_TERMINATION
$#  endtim    endcyc     dtmin    endeng    endmas
0.03039433         0       0.0       0.0       0.0
*CONTROL_TIMESTEP
$#  dtinit    tssfac      isdo    tslimt     dt2ms      lctm     erode     ms1st
       0.0       0.9         0       0.0       0.0         0         0         0
*CONTROL_ENERGY
$#    hgen      rwen    slnten     rylen
         2         2         2         2
*DATABASE_GLSTAT
$#      dt    binary      lcur     ioopt
3.03943e-5         3         0         1
*DATABASE_SECFORC
$#      dt    binary      lcur     ioopt
3.03943e-5         3         0         1
*DATABASE_NODOUT
$#      dt    binary      lcur     ioopt
3.03943e-5         3         0         1
*DATABASE_HISTORY_NODE
$#     id1       id2       id3       id4       id5       id6       id7       id8
      8603
*DATABASE_BINARY_D3PLOT
$#      dt      lcdt      beam     npltc    psetid
0.00075986         0         0         0         0
*DATABASE_CROSS_SECTION_PLANE_ID
$#    csid  title
         1load_block
$#    psid       xct       yct       zct       xch       ych       zch    radius
         1      10.0       0.0       7.2      10.0       0.0       8.2       0.0
$#    xhev      yhev      zhev      lenl      lenm        id     itype
      11.0       0.0       7.2       0.0       0.0         0         0
*DEFINE_CURVE
$#    lcid      sidr       sfa       sfo      offa      offo    dattyp
         1         0       1.0       1.0       0.0       0.0         0
$#                a1                  o1
                 0.0                 0.0
        0.0003039433          0.02447174
        0.0006078866           0.0954915
          0.00091183           0.2061074
         0.001215773           0.3454915
         0.001519717                 0.5
          0.00182366           0.6545085
         0.002127603           0.7938926
         0.002431547           0.9045085
          0.00273549           0.9755283
         0.003039433                 1.0
          0.03039433                 1.0
*BOUNDARY_PRESCRIBED_MOTION_SET
$#    nsid       dof       vad      lcid        sf
       202         3         0         1  259.7437
*BOUNDARY_PRESCRIBED_MOTION_SET
$#    nsid       dof       vad      lcid        sf
       203         3         0         1 -259.7437
*INCLUDE
model.k
*INCLUDE
material.k
*END
