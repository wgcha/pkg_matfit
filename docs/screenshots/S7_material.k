$# matfit lsdyna-mat024-erosion/1 model=plastic_erosion@1 units=ton-mm-s-N-MPa
*MAT_ELASTIC_TITLE
die
$#     mid        ro         e        pr        da        db         k
         1   2.33e-9  123807.4      0.28       0.0       0.0       0.0
*MAT_ELASTIC_TITLE
emc
$#     mid        ro         e        pr        da        db         k
         2      2e-9  31508.95       0.3       0.0       0.0       0.0
*MAT_ADD_EROSION
$#     mid      excl    mxpres     mneps    effeps    voleps    numfip       ncs
         2       0.0       0.0       0.0       0.0       0.0       1.0       1.0
$#  mnpres     sigp1     sigvm     mxeps     epssh     sigth   impulse    failtm
       0.0       0.0       0.0      0.03       0.0       0.0       0.0       0.0
